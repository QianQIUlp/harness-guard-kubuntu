# Third-party material

Everything here is under the [MIT licence](LICENSE), except for the two files and the fonts named next.

Parts of `apparmor/claude-desktop-guard` and `apparmor/abstractions/harness-guard-electron`
are adapted from
[roddhjav/apparmor.d](https://github.com/roddhjav/apparmor.d) at commit
`f9ee26eb2d44db2a0ae0fd546cdd845f1bb86c2a`, Copyright (C) 2024-2026 Alexandre Pujol,
licensed [GPL-2.0-only](LICENSES/GPL-2.0.txt), and so are these two files as a whole.

The website's fonts, `site/assets/fonts/*.woff2`, are subsets of IBM Plex (Copyright 2017-2020 IBM Corp.)
and Noto CJK (Copyright 2014-2024 Adobe), renamed and licensed
[OFL-1.1](site/assets/fonts/OFL.txt).

The GTK window-button defaults are compiled at install time from the system's
`gsettings-desktop-schemas` files; nothing from that package is vendored here.

The console uses PyQt6 (GPL-3.0-only) as Ubuntu packages it; nothing from it is included here.
