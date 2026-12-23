# Other people's work it uses

The assistant's own code is under the GNU Affero General Public License,
version 3 or later (`LICENSE`); whose it is, file by file, is in `AUTHORS` and
at the top of each file. Its voice at the Mac is built on backtalk by Jared
Rhodenizer, under the same license.

Only the orb's noise, below, is kept in this repository (`orb/noise.js`, and
again for the iPhone app in `ios/AssistantApp/OrbNoise.swift`). For the rest, `install.sh` downloads uv, at the version and checksum named there,
which brings Python; each package, at the exact version and checksum in
`requirements.txt`; the speech models, at the versions and checksums in
`assistant/models.py`; and Electron, at the ones in `assistant/orb_build.py`.
Each one's full license comes with it, or is on its page: for uv, at
github.com/astral-sh/uv; for Python, in its folder under `.tools`; for a
package, in its folder under `.venv`; for a model, at Hugging Face; for
Electron, inside the built orb. The licenses below are what
each package says about itself, read from the versions that were tested.

## What installs it

| What | Version | License |
|---|---|---|
| uv, which brings Python and the packages (github.com/astral-sh/uv) | 0.13.4 | MIT OR Apache-2.0 |
| Python, in the ready-made form uv brings (github.com/astral-sh/python-build-standalone) | 3.12 | Python Software Foundation License Version 2; the libraries built into it have their own |

## Speech models

| Model | Where it comes from | License |
|---|---|---|
| Kokoro-82M, the voice | hexgrad, on Hugging Face | Apache-2.0 |
| Whisper small.en, the listening | OpenAI, converted for Apple silicon by the MLX community on Hugging Face | Apache-2.0 on OpenAI's own model page; the conversion names none of its own |
| en_core_web_sm, for working out how English is said | Explosion (spaCy) | MIT (the package below) |

## The orb

| What | Version | License |
|---|---|---|
| Electron, the app the orb is made from | 45.8.2 | MIT, with the notice below |
| webgl-noise, the noise its face is drawn with (github.com/stegu/webgl-noise) | `src/noise3D.glsl` at commit 22434e04d775 | MIT, kept at the top of `orb/noise.js` and `OrbNoise.swift` |

```
Copyright (c) Electron contributors
Copyright (c) 2013-2020 GitHub Inc.
```

The noise is by Ashima Arts and Stefan Gustavson, used exactly as they publish
it. Their notices and their whole license are in `orb/noise.js`, which goes into
the built orb too, and in `ios/AssistantApp/OrbNoise.swift`, which is the same
noise for the iPhone app. The rest of the orb's face is this project's own.

Electron has Chromium, Node.js, FFmpeg and more inside it, each under its own
license. Electron's license and all of theirs are kept in the built orb, in
`Contents/Resources`, as `Electron LICENSE` and `Electron LICENSES.chromium.html`.

## What makes the iPhone app

Only for an owner who puts the app on a phone (`tools/build_app.py`), and not in
the app: XcodeGen by Yonas Kolb (github.com/yonaskolb/XcodeGen),
under the MIT license, which comes with it. It's brought from its own releases
at the version and checksum in `tools/build_app.py`. Xcode is Apple's, under
Apple's own terms, and the owner gets it from Apple.

## What listens for a wake name, in the app

Only in the app of an owner who had a wake name made: ONNX Runtime 1.24.2 by
Microsoft (github.com/microsoft/onnxruntime), under the MIT license. It runs the
listener on the phone. `tools/build_app.py` brings it from Microsoft's own package
at nuget.org, at the version and checksum in that file. Its license and the
notices of everything inside it are put into the app with it
(`WakeEngine-LICENSE.txt`, `WakeEngine-NOTICES.txt`).

## What makes a wake name

Only for an owner who has one made (`tools/wake_name`). LiveKit WakeWord 2.1.4
and livekit-wakeword-bench 0.1.3, by LiveKit, Inc.
(github.com/livekit/livekit-wakeword, github.com/livekit/wakeword-bench), are
under the Apache License 2.0, and so are the ready-trained parts it starts from
and the models made with it; its NOTICE says so. They're brought from PyPI, with
every package they need, at the versions and checksums in
`tools/wake_name/requirements.txt`, and deleted when the name is made. Each one's
own license comes with it.

The listener that's made is the owner's own, and isn't in this project. It
learns from voices LiveKit's service makes, under the owner's own account and
LiveKit's terms, and against noise and room sound that the tool downloads from
Hugging Face: MUSAN and part of the DNS Challenge's noise (both CC BY 4.0), MIT's
room recordings, and LibriSpeech (CC BY 4.0). The sound it's tried on has some for
non-commercial use only (WHAM!, ESC-50, Treble10). None of that sound is in the
listener or in this project.

## An app setup can bring

Obsidian isn't part of this project or packed with it. When the owner says yes,
setup brings the app from its makers' own releases (Dynalist Inc.,
github.com/obsidianmd/obsidian-releases), at the version and checksum in
`assistant/obsidian.py`. It isn't open source: it's free to use under its own
terms, at obsidian.md/terms.

## A program the owner can bring

God's Eye View by Bilawal Sidhu (github.com/bilawalsidhu/gods-eye-view) isn't part of
this project or packed with it, and setup doesn't bring it. It's under the MIT license,
which comes with it. An owner who wants the globe puts it on the Mac by `docs/globe.md`, at
the commit in `assistant/gev_globe.py`. The assistant starts it as a program of its own,
and `assistant/gev_steer.js`, which is this project's, is loaded into its page while it
runs. What it shows comes from many public sources, each with its own terms: its
`DATA_SOURCES.md` and `THIRD_PARTY_NOTICES.md` name them.

## A program setup can bring

ffmpeg isn't part of this project or packed with it. Only when the owner turns on
the premium voice, setup brings version 9.0 for it, as the program built and
published in the Python package imageio-ffmpeg 0.8.2
(github.com/imageio/imageio-ffmpeg), at the version and checksum in
`assistant/models.py`. This build is under the GNU General Public License,
version 2 or later. The assistant runs it as a program of its own. Its source is
at ffmpeg.org, and running it with `-L` shows its license.

## Python packages

Two packages in `requirements.txt` are only for Linux (evdev and
python-xlib), so a Mac never installs them and they aren't listed.

| Package | Version | License |
|---|---|---|
| addict | 2.4.0 | MIT License |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| babel | 2.19.0 | BSD-3-Clause |
| blis | 1.3.4 | BSD License |
| catalogue | 2.0.10 | MIT License |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| claude-agent-sdk | 0.2.200 | MIT License |
| click | 8.5.1 | BSD-3-Clause |
| cloudpathlib | 0.26.0 | MIT License |
| cloudpickle | 3.1.3 | BSD-3-Clause |
| confection | 1.3.4 | MIT License |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| csvw | 4.2.0 | Apache Software License |
| curated-tokenizers | 0.0.10 | MIT License |
| curated-transformers | 0.1.1 | MIT |
| cymem | 2.0.16 | MIT License |
| dlinfo | 2.0.0 | MIT |
| docopt | 0.6.2 | MIT License |
| en-core-web-sm | 3.8.0 | MIT |
| espeakng-loader | 0.2.4 | none given in its package; the eSpeak NG library inside it is under the GNU GPL, version 3 or later |
| filelock | 4.7.0 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| h2 | 4.4.1 | MIT |
| hf-xet | 1.8.2 | Apache-2.0 |
| hpack | 4.2.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| huggingface-hub | 2.8.0 | Apache Software License |
| hyperframe | 6.1.0 | MIT |
| idna | 3.22 | BSD-3-Clause |
| isodate | 0.7.2 | BSD License |
| jinja2 | 3.1.6 | BSD License |
| joblib | 1.6.0 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| kernels | 0.19.3 | Apache-2.0 |
| kokoro | 0.9.4 | Apache Software License |
| language-tags | 1.3.2 | MIT |
| llvmlite | 0.50.0 | BSD-2-Clause AND Apache-2.0 WITH LLVM-exception |
| loguru | 0.8.0 | MIT License |
| markdown-it-py | 4.4.0 | MIT License |
| markupsafe | 3.0.4 | BSD-3-Clause |
| mcp | 2.4.0 | MIT License |
| mcp-types | 2.4.0 | MIT License |
| mdurl | 0.1.2 | MIT License |
| misaki | 0.9.4 | Apache Software License |
| mlx | 0.33.0 | MIT |
| mlx-metal | 0.33.0 | MIT |
| mlx-whisper | 0.4.3 | MIT |
| more-itertools | 11.2.1 | MIT |
| mpmath | 1.3.0 | BSD License |
| murmurhash | 1.0.16 | MIT License |
| networkx | 3.7 | BSD-3-Clause |
| num2words | 0.5.14 | GNU Library or Lesser General Public License (LGPL) |
| numba | 0.68.1 | BSD License |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| opentelemetry-api | 1.46.2 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| phonemizer-fork | 3.3.2 | GNU General Public License v3 or later (GPLv3+) |
| preshed | 3.0.16 | MIT License |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pyjwt | 2.15.1 | MIT |
| pynput | 1.8.2 | GNU Lesser General Public License v3 (LGPLv3) |
| pyobjc-core | 13.1 | MIT |
| pyobjc-framework-applicationservices | 13.1 | MIT |
| pyobjc-framework-cocoa | 13.1 | MIT |
| pyobjc-framework-coretext | 13.1 | MIT |
| pyobjc-framework-quartz | 13.1 | MIT |
| pyparsing | 3.3.4 | MIT |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| python-multipart | 0.0.37 | Apache-2.0 |
| pyyaml | 6.0.5 | MIT License |
| rdflib | 7.6.0 | BSD License |
| referencing | 0.37.0 | MIT |
| regex | 2026.12.19 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache Software License |
| rfc3986 | 1.5.0 | Apache Software License |
| rich | 15.0.0 | MIT License |
| rpds-py | 2026.9.1 | MIT |
| safetensors | 0.8.0 | Apache Software License |
| scipy | 1.18.1 | BSD License |
| segments | 2.4.0 | Apache Software License |
| setuptools | 80.10.2 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| six | 1.17.0 | MIT License |
| smart-open | 10.0.5 | MIT |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| sounddevice | 0.5.6 | MIT |
| spacy | 3.8.21 | MIT License |
| spacy-curated-transformers | 0.3.1 | MIT |
| spacy-legacy | 3.0.12 | MIT License |
| spacy-loggers | 1.0.5 | MIT |
| srsly | 2.5.6 | MIT License |
| sse-starlette | 4.0.1 | BSD-3-Clause |
| starlette | 1.11.2 | BSD-3-Clause |
| sympy | 1.14.0 | BSD License |
| termcolor | 3.4.0 | MIT |
| thinc | 10.0.0 | MIT License |
| tiktoken | 0.14.0 | MIT License |
| tokenizers | 0.23.3 | Apache Software License |
| tomlkit | 0.15.3 | MIT |
| torch | 2.14.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT |
| tqdm | 4.70.2 | MPL-2.0 AND MIT |
| transformers | 5.27.1 | Apache 2.0 License |
| truststore | 0.10.5 | MIT |
| typer | 0.29.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| tzdata | 2026.6 | Apache-2.0 |
| uritemplate | 4.2.0 | BSD 3-Clause OR Apache-2.0 |
| urllib3 | 2.8.1 | MIT |
| uvicorn | 0.58.0 | BSD-3-Clause |
| wasabi | 1.1.3 | MIT |
| weasel | 1.1.0 | MIT License |
| webrtcvad-wheels | 2.0.14.post1 | MIT License |
| wrapt | 2.5.2 | BSD-2-Clause |

## Licenses worth knowing about

Most of these let anyone use, change and share them with few conditions. A
few ask more of someone who shares a changed copy:

- **eSpeak NG** (inside espeakng-loader) and **phonemizer-fork**: the GNU
  General Public License, version 3 or later. They turn written words into
  sounds for the voice.
- **pynput** and **num2words**: the GNU Lesser General Public License.
- **certifi** and part of **tqdm**: the Mozilla Public License 2.0.

The assistant's own license, the GNU Affero General Public License, works
with all of these. Anyone giving away a changed copy should read them.
