# Quicksilver

A fast, private web browser for Windows, macOS and Linux. Part of the [Mercury Project](https://mercprojects.github.io).

- Vertical tabs, private windows and find in page
- Built-in blocking of ad and tracking hosts
- Your choice of search engine: Google, Bing, DuckDuckGo, Brave Search or Ecosia
- Dark and light appearance

Two editions share the look and the blocklist:

| Edition | Engine | Source |
|---|---|---|
| Windows and macOS | Chromium (Electron) | `desktop/` |
| Linux and Mercury | WebKit (WebKitGTK) | everything else |

## Windows and macOS

Build with a current Node.js:

```bash
cd desktop
npm install
npx electron-builder --win --mac
```

This gives `Quicksilver Setup <version>.exe` and `Quicksilver.app` in `desktop/dist/`.

## Linux

Needs Python 3, GTK 3 and WebKit2GTK 4.1 (`gir1.2-webkit2-4.1`).

```bash
./install.sh
```

`./uninstall.sh` removes it again. To run from the source tree without installing:

```bash
python3 quicksilver.py
```

The Linux edition also has WebExtensions support, saves passwords in the system keyring, has a home page with tiles and weather, and imports bookmarks from Firefox and Chrome.

`orange.png` is required in both editions (`branding/orange.png`, `desktop/orange.png`). Quicksilver will not start without it.

## License

See [LICENSE](LICENSE).
