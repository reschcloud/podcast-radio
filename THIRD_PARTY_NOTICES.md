# Third-party notices

Podcast Radio itself is licensed under the EUPL-1.2 (see [LICENSE](LICENSE)). It ships the
following third-party components. Their license texts are in the listed locations and are
included in every release artifact.

| Component | Version | License | License text |
|---|---|---|---|
| [Material Design Icons](https://pictogrammers.com/library/mdi/) (Pictogrammers, `@mdi/svg`): SVG path data in `app/icons_mdi.py` and `app/static/favicon.svg` | 7.4.47 | Apache-2.0 | `LICENSES/Apache-2.0.txt` |
| DejaVu fonts (Debian package `fonts-dejavu-core`, if present in the base image) | from the Debian base image | Bitstream-Vera AND LicenseRef-DejaVu-public-domain | `/usr/share/doc/fonts-dejavu-core/copyright` in the image |

Libraries installed as dependencies at build time:

- **Python packages** from `requirements.txt` (FastAPI, Starlette, Uvicorn, SQLAlchemy,
  Alembic, feedparser, httpx, Jinja2, itsdangerous, pydantic, pydantic-settings,
  python-multipart, tzdata, webauthn and their transitive dependencies) are installed as separate
  packages; their license texts are part of each package in the image
  (`site-packages/<package>-<version>.dist-info/`).
- **Debian packages** in the `python:3.15-slim` base image and the installed `ffmpeg`,
  `util-linux`, `tzdata` and `ca-certificates` packages are separate works under their own
  licenses; their notices are in `/usr/share/doc/` in the image.

## Compatibility with the EUPL-1.2

- MIT, BSD, Apache-2.0, PSF-2.0 and similar permissive licenses are compatible with the
  EUPL-1.2; their notices are kept above.
- No AGPL, SSPL, Commons Clause or proprietary package is shipped. No GPL-only Python
  package is shipped.
- The container image contains `ffmpeg` from Debian (`apt-get install ffmpeg`). The app
  calls it as a separate program and does not link it. The Debian build includes GPL and
  LGPL components; its license texts are in `/usr/share/doc/ffmpeg*/copyright` in the
  image, and the source is available from Debian.

The visual tokens in `app/static/style.css` follow the author's own project template
(`DESIGN.md`) and are relicensed under the EUPL-1.2.
