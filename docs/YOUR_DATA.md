# Connecting your own data

Jarvis doesn't import your data or keep a copy of it. It works with your data
where it already is, on your Mac: your files, your apps (Reminders, Calendar,
Contacts, Notes, Messages, Mail, Music), your Shortcuts and your browser.
There's nothing to upload and no account to create. Connecting a kind of data
means one or more of:

1. **letting macOS allow it**: the first time Jarvis uses an app or folder,
   macOS asks you;
2. **telling Jarvis where things are**, in `config.toml`;
3. **signing in once**, for websites Jarvis reads itself;
4. **telling Jarvis facts about you**, which it remembers.

This guide goes through each kind of data: what to do, what Jarvis can then
reach, and how to disconnect it again. It assumes you've done the
[quick start](../README.md#quick-start-macos-apple-silicon).

## Your settings file

```bash
jarvis config init      # writes ~/Library/Application Support/Jarvis/config.toml
jarvis config show      # the settings Jarvis is using, as JSON
```

Open `config.toml` in any text editor. Every section is listed with its
defaults in the README's [Configuration](../README.md#configuration) table.
After changing it, run `jarvis service restart` so the background service
picks up the change (`jarvis run` reads it each time).

## Who macOS asks about

Jarvis runs as a Python program, not an app, so macOS asks about the program
that started it:

* **Terminal** (or iTerm, VS Code…) when you use `jarvis run`, `jarvis shell`
  or `jarvis listen`;
* **Python** when you use the shortcut (⌃⌥⌘J), the background service or
  your iPhone.

So you may see each question twice, once for each. To get the questions over
with, try one request per app in a terminal and then the same one with the
shortcut:

```text
show my reminders
what's on my calendar today?
what's Sam's phone number?
find my note about the trip
what's playing?
```

If you clicked "Don't Allow", change it in **System Settings > Privacy &
Security**: **Automation** for apps, **Files and Folders** for Desktop,
Documents and Downloads, **Microphone** for voice, and **Screen & System
Audio Recording** for the screen tools. Jarvis never needs Full Disk Access,
so don't grant it.

## Files and code projects

Jarvis can read anywhere in your home folder, and change files only on the
Desktop and in Documents and Downloads. It looks for code projects in the
usual folders (`~/Desktop`, `~/Documents`, `~/Developer`, `~/Projects`,
`~/code`, `~/src`, `~/repos`, `~/dev`, `~/GitHub`, `~/workspace`).

To add your own places, for example a projects folder and an external drive:

```toml
[files]
read_roots = ["~", "/Volumes/Work"]
write_roots = ["~/Desktop", "~/Documents", "~/Downloads", "/Volumes/Work/Inbox"]
project_roots = ["~/Code", "/Volumes/Work/repos"]
blocked_paths = ["~/Library", "~/.Trash", "~/Documents/Taxes"]
```

* **`read_roots`**: folders Jarvis may search and read.
* **`write_roots`**: folders it may create, rename, move and organize files
  in. Keep this list short.
* **`project_roots`**: folders `projects.find` searches, in order.
* **`blocked_paths`**: folders it must never touch, even inside the roots
  above. Add anything private.

Some things stay out of reach whatever you set: hidden files and folders
(`.ssh`, `.env`, `.git`), key files (`*.pem`, `id_rsa`) and
`~/Library`. Jarvis never overwrites a file or deletes one for good: `trash`
moves it to the Trash and always asks first.

## Reminders, Calendar, Contacts, Notes, Messages and Mail

Jarvis uses the apps on your Mac, so it sees whatever accounts those apps
have. **To connect Google, Microsoft (Exchange or Outlook.com), Yahoo or
another account**, add it in **System Settings > Internet Accounts** and turn
on its calendars, contacts, mail or notes. They then appear in Calendar,
Contacts, Mail and Notes, and Jarvis can use them too. iCloud works the same
way, which is how reminders and notes reach your iPhone.

| App | What Jarvis uses | Set up |
|---|---|---|
| Reminders | Your default list, or the list you name ("add milk to my Shopping list") | Choose the default list in Reminders > Settings |
| Calendar | Reads every calendar, subscribed ones such as holidays included. Adds events to the first calendar you can edit, or the one you name ("add … to my Work calendar") | Turn on the calendars you want in Calendar, or in Internet Accounts |
| Contacts | Names and nicknames, plus the related names on **your own card** | See "Who 'mom' is" below |
| Notes | Searches every note except locked ones. New notes go to the default folder, or the folder you name | Choose the default account in Notes > Settings |
| Messages | Sends with iMessage, or SMS through your iPhone | Sign in to iMessage in Messages. For SMS, turn on Text Message Forwarding for this Mac on your iPhone (Settings > Apps > Messages, or Settings > Messages before iOS 18) |
| Mail | Drafts and sends from Mail's default account | Add your account in Mail, or in Internet Accounts |

**Who "mom" is.** Open Contacts, select your own card (Card > Make This My
Card if it isn't yet), choose Edit, and add **related names**: "mother",
"father", "spouse", "partner", "brother", "sister", "son", "daughter",
"manager" or "assistant", each linked to a contact. Then "text mom…" and
"email my manager…" find the right person. Jarvis also understands "mum",
"dad", "wife", "husband" and "boss". Without a related name it looks for a
contact called "Mom". When several people or numbers match, it asks which one
and never guesses.

Sending a text or an email **always** asks first, showing the name, the number
or address and the exact text. No setting turns that off.

## Music and Apple Shortcuts

* **Music** works with the songs and playlists in your Music library (not the
  Apple Music catalogue). macOS asks once for permission to control Music.
* **Shortcuts** reach everything else: HomeKit scenes, Focus modes,
  brightness, and the actions other apps add to Shortcuts. Make a shortcut in
  the Shortcuts app, then say "run my Living Room Lights shortcut". Running a
  shortcut asks first, because Jarvis can't see what it does. To let one run
  without asking:

  ```toml
  [shortcuts]
  trusted = ["Living Room Lights", "Set Brightness"]
  ```

## Websites and online accounts

* **Opening a website** ("open youtube") uses **your own** browser, already
  signed in. Nothing to set up.
* **Reading or acting on a page** ("search the web for…", "what does this
  page say") uses Jarvis's own browser profile, which starts signed out. Sign
  in once for each site you want it to use:

  ```bash
  jarvis browser login               # Google: Gmail, YouTube, Drive…
  jarvis browser login github.com    # any other site
  ```

  A normal Chrome window opens with Jarvis's profile. Sign in, close the
  window, and Jarvis stays signed in. It never types passwords and asks
  before buying, sending or posting. Your own Chrome profile and saved
  passwords aren't touched or copied. See
  [Your browser and Jarvis's browser](../README.md#your-browser-and-jarviss-browser).

## Online services, through your own n8n

For services that have no Mac app, such as Slack, Notion, Google Sheets, a
CRM or a home server, connect them to your own [n8n](https://n8n.io),
running on this Mac, and list the workflows Jarvis may run:

```toml
[n8n]
url = "http://127.0.0.1:5678"

[[n8n.workflows]]
name = "Post to Slack"
webhook = "jarvis/slack"
description = "post a message to the team channel"
risk = "high"                    # high: always asks
```

Your passwords and API keys for those services stay in n8n. If you protect
the webhooks with Header Auth, save the token with `jarvis n8n token`. It
goes to the macOS Keychain, never to a file. `jarvis n8n list` shows what's
set up. Details:
[Online services (n8n)](../README.md#online-services-n8n).

## Facts about you

Tell Jarvis things once and it uses them later:

```text
remember that my editor is Visual Studio Code     → later: "open my editor"
```

Or from a terminal: `jarvis memory remember editor "Visual Studio Code"`.
`jarvis memory show` lists everything it remembers. Jarvis refuses to
remember passwords, PINs, card numbers and keys, and it never remembers an
approval. Details: [Memory and workflows](../README.md#memory-and-workflows).

## Weather, language and voice

```toml
[weather]
location = "Pune"          # your home place; only this name is sent to Open-Meteo
units = "celsius"

[voice]
language = "en"            # or "hi", "es", "fr"…, or "auto"
```

Spoken replies and push-to-talk are off until you turn them on; see
[Voice](../README.md#voice).

## Your iPhone

To send requests from your iPhone ("Hey Siri, Jarvis"), run
`jarvis remote setup` and follow the steps it prints. It's off until you do.
See [From your iPhone](../README.md#from-your-iphone).

## What leaves your Mac

Jarvis itself sends nothing, unless you ask for something that needs the
internet:

* the weather: the place name goes to Open-Meteo;
* websites you ask Jarvis to open, search or read;
* texts and emails you approve;
* the n8n workflows you list, sent to your own n8n;
* the downloads you start: `jarvis model download` and `jarvis voice download`.

The AI model and speech recognition run on your Mac, so your requests and
your voice stay here. Your apps keep syncing through their own accounts
(iCloud, Google…) as they always do. Tokens are kept in the Keychain, and the
logs leave out passwords and keys.

## Disconnecting

| To stop Jarvis using… | Do this |
|---|---|
| One app (Reminders, Mail…) | System Settings > Privacy & Security > Automation: turn the app off under Terminal and Python. Or take its tools out of `[policy] enabled_tools`, for example remove `"messages.*"` |
| A folder | Remove it from `[files]` `read_roots` or `write_roots`, or add it to `blocked_paths` |
| An online account | Turn it off in System Settings > Internet Accounts (this affects your apps too) |
| Jarvis's browser sign-ins | Delete `~/Library/Application Support/Jarvis/browser-profile` |
| n8n | Remove the workflows from `config.toml`. The n8n token stays in the Keychain until you delete it there |
| Your iPhone | `jarvis remote off` (deletes the token) |
| What it remembers | `jarvis memory clear` (or `--preferences`, `--history`, `--workflows`) |

Run `jarvis service restart` after changing `config.toml`.
