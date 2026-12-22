# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The speech models: which files, from where, and what each must be.

Listening is Whisper and the voice is Kokoro, both run on this Mac. Their
files come from Hugging Face, each at one fixed version there and checked
against the checksum here (downloads.py), and are kept in the assistant's own
folder. ears.py and mouth.py read them from there and never ask Hugging Face,
unless the settings name one that isn't here.

Moving one to a newer version is a release step: the new version's id and
checksums here, then hear it talk and talk to it.

There's one copy of each in memory, and somebody at the Mac and somebody on a
phone can want it at the same moment. So each does one piece of work at a
time, the Mac's first (`Turns`).

With an ElevenLabs voice switched on there's one thing more: ffmpeg, the
program that turns what they send into sound. It isn't part of the assistant or
packed with it. It comes ready-made from the imageio project's own package,
checked the same way, and only once the owner has said yes to that voice.

    python -m assistant.models      brings down the ones the settings name and the voices setup offers, and checks them
"""
from __future__ import annotations

import contextlib
import os
import shutil
import sys
import threading
import zipfile
from pathlib import Path

from assistant import config, downloads, private_logs

FROM = "https://huggingface.co/{repo}/resolve/{version}/{file}"
FOLDER = private_logs.HOME / "models"
BIGGEST = 2_000_000_000
DEFAULT_VOICE = "bm_lewis"
SAMPLES = ("bm_lewis", "af_heart", "am_michael")          # the ones setup lets the owner hear (voice_samples.py)

LISTENING_REPO = "mlx-community/whisper-{}-mlx"
# setting: (the version, {file: checksum})
LISTENING = {
    "tiny.en": ("5f4dafbb28e62a53c1b10426ff7eed36ca733bf7", {
        "config.json": "452e616242261333a661bc86db762b3720d6cc7e2eccd3d8e19a631871c26dd9",
        "weights.npz": "4627203f0807d6496dda0d200e893b04ff24c98e73aa51c485c06203a0330b17"}),
    "base.en": ("aa0678c3466ed62c5c6114ec600a0e1f96820089", {
        "config.json": "b0f55e86f8092c1188306dc346742253f759aecea0da7b00ae526e566fd53b14",
        "weights.npz": "b6c8ee500656e04e8e57c2949a5253f0dda002ba36cd1561846574dbcf01132e"}),
    "small.en": ("52a88bf6e98b114a210c21bb83e22d6e1505cb73", {
        "config.json": "40028e43687458e79ba89cc16bf14184c5414a5cbc00fd511f8f78d138647afd",
        "weights.npz": "1bb29b030aca711a035f7a084a0eefac6251ecc2bdd356fa748858fbad082f5a"}),
    "medium.en": ("8d0335069b551e8586b8a4680674403d9417dfe4", {
        "config.json": "20f1b6b70cab52e6669c2a095fd3bcc16aa25c7e367d29060f876d4728832b45",
        "weights.npz": "66cda8c3df03af0b922764620d46734240ab82c54348c5848238c8604bdadbdb"}),
}
VOICE_REPO = "hexgrad/Kokoro-82M"
VOICE_VERSION = "f3ff3571791e39611d31c381e3a41a3af07b4987"
SPEAKING = {
    "config.json": "5abb01e2403b072bf03d04fde160443e209d7a0dad49a423be15196b9b43c17f",
    "kokoro-v1_0.pth": "496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4",
}
# American (a) and British (b), women's (f) and men's (m).
VOICES = {
    "af_alloy": "6d877149dd8b348fbad12e5845b7e43d975390e9f3b68a811d1d86168bef5aa3",
    "af_aoede": "c03bd1a4c3716c2d8eaa3d50022f62d5c31cfbd6e15933a00b17fefe13841cc4",
    "af_bella": "8cb64e02fcc8de0327a8e13817e49c76c945ecf0052ceac97d3081480e8e48d6",
    "af_heart": "0ab5709b8ffab19bfd849cd11d98f75b60af7733253ad0d67b12382a102cb4ff",
    "af_jessica": "cdfdccb8cc975aa34ee6b89642963b0064237675de0e41a30ae64cc958dd4e87",
    "af_kore": "8bfbc512321c3db49dff984ac675fa5ac7eaed5a96cc31104d3a9080e179d69d",
    "af_nicole": "c5561808bcf5250fe8c5f5de32caf2d94f27e57e95befdb098c5c85991d4c5da",
    "af_nova": "e0233676ddc21908c37a1f102f6b88a59e4e5c1bd764983616eb9eda629dbcd2",
    "af_river": "e149459bd9c084416b74756b9bd3418256a8b839088abb07d463730c369dab8f",
    "af_sarah": "49bd364ea3be9eb3e9685e8f9a15448c4883112a7c0ff7ab139fa4088b08cef9",
    "af_sky": "c799548aed06e0cb0d655a85a01b48e7f10484d71663f9a3045a5b9362e8512c",
    "am_adam": "ced7e284aba12472891be1da3ab34db84cc05cc02b5889535796dbf2d8b0cb34",
    "am_echo": "8bcfdc852bc985fb45c396c561e571ffb9183930071f962f1b50df5c97b161e8",
    "am_eric": "ada66f0eefff34ec921b1d7474d7ac8bec00cd863c170f1c534916e9b8212aae",
    "am_fenrir": "98e507eca1db08230ae3b6232d59c10aec9630022d19accac4f5d12fcec3c37a",
    "am_liam": "c82550757ddb31308b97f30040dda8c2d609a9e2de6135848d0a948368138518",
    "am_michael": "9a443b79a4b22489a5b0ab7c651a0bcd1a30bef675c28333f06971abbd47bd37",
    "am_onyx": "e8452be16cd0f6da7b4579eaf7b1e4506e92524882053d86d72b96b9a7fed584",
    "am_puck": "dd1d8973f4ce4b7d8ae407c77a435f485dabc052081b80ea75c4f30b84f36223",
    "am_santa": "7f2f7582fa2b1f160e90aafe6d0b442a685e773608b6667e545d743b073e97a7",
    "bf_alice": "d292651b6af6c0d81705c2580dcb4463fccc0ff7b8d618a471dbb4e45655b3f3",
    "bf_emma": "d0a423deabf4a52b4f49318c51742c54e21bb89bbbe9a12141e7758ddb5da701",
    "bf_isabella": "cdd4c37003805104d1d08fb1e05855c8fb2c68de24ca6e71f264a30aaa59eefd",
    "bf_lily": "6e09c2e481e2d53004d7e5ae7d3a325369e130a6f45c35a6002de75084be9285",
    "bm_daniel": "fc3fce4e9c12ed4dbc8fa9680cfe51ee190a96444ce7c3ad647549a30823fc5d",
    "bm_fable": "d44935f3135257a9064df99f007fc1342ff1aa767552b4a4fa4c3b2e6e59079c",
    "bm_george": "f1bc812213dc59774769e5c80004b13eeb79bd78130b11b2d7f934542dab811b",
    "bm_lewis": "b5204750dcba01029d2ac9cec17aec3b20a6d64073c579d694a23cb40effbd0e",
}


# From pypi.org/project/imageio-ffmpeg: the package for Apple silicon, and the one file wanted out of it.
FFMPEG_VERSION = "9.0"
FFMPEG_FROM = ("https://files.pythonhosted.org/packages/dc/4d/6dd3d55215c69761ffcdd5042ac761cc8b70f2777f363e0e7850336523d0/"
               "imageio_ffmpeg-0.8.2-py3-none-macosx_12_0_arm64.whl")
FFMPEG_PACKAGE = "113f7c0b6ea4bbc67005ddb0d8b63ed27a35b01c13c79ea9c459442f627aa4f3"
FFMPEG_INSIDE = "imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0"
FFMPEG_SHA256 = "591260c945d0eef150e3bf82b0ef988bd36a9cecc18ff05d6679617159f0a95e"


class Turns:
    """One at a time, and whoever is at the Mac before a phone."""

    def __init__(self):
        self._changed = threading.Condition()
        self._busy, self._mac_waits = False, 0

    @contextlib.contextmanager
    def one(self, phone: bool = False):
        with self._changed:
            self._mac_waits += not phone
            try:
                self._changed.wait_for(lambda: not self._busy and not (phone and self._mac_waits))
                self._busy = True
            finally:
                self._mac_waits -= not phone
        try:
            yield
        finally:
            with self._changed:
                self._busy = False
                self._changed.notify_all()


LISTENING_TURNS, SPEAKING_TURNS = Turns(), Turns()


def _files(repo: str, version: str, files: dict[str, str], folder: Path, check: bool, say) -> Path:
    """The folder with these files in it, bringing down any that aren't there,
    and with `check` any that aren't what they should be."""
    for name, checksum in files.items():
        here = folder / name
        if here.exists() and (not check or downloads.sha256(here) == checksum):
            continue
        say(f"Downloading {name} ({repo.split('/')[1]})...")
        try:
            downloads.fetch(FROM.format(repo=repo, version=version, file=name), checksum, here, BIGGEST)
        except downloads.Failed as e:
            raise downloads.Failed(f"{name} ({repo}) {e}") from None
    return folder


def _listening_folder(name: str) -> Path:
    return FOLDER / f"whisper-{name}-{LISTENING[name][0][:12]}"


def listening(name: str, check: bool = False, say=print) -> str:
    """What mlx_whisper should load for this setting: a folder here, or for one
    this file doesn't know, its name at Hugging Face."""
    repo = LISTENING_REPO.format(name)
    if name not in LISTENING:
        return repo
    version, files = LISTENING[name]
    return str(_files(repo, version, files, _listening_folder(name), check, say))


def speaking(check: bool = False, say=print) -> tuple[str, str]:
    """(the voice model's own settings, the model)."""
    folder = _files(VOICE_REPO, VOICE_VERSION, SPEAKING, _voice_folder(), check, say)
    return str(folder / "config.json"), str(folder / "kokoro-v1_0.pth")


def voice(name: str, check: bool = False, say=print) -> str:
    """What Kokoro should load for this voice: its file here, or for one this
    file doesn't know, the name as it is. Several with commas are blended."""
    out = []
    for one in (name or DEFAULT_VOICE).split(","):
        if one in VOICES:
            _files(VOICE_REPO, VOICE_VERSION, {f"voices/{one}.pt": VOICES[one]}, _voice_folder(), check, say)
            one = str(_voice_folder() / "voices" / f"{one}.pt")
        out.append(one)
    return ",".join(out)


def _voice_folder() -> Path:
    return FOLDER / f"kokoro-{VOICE_VERSION[:12]}"


def ffmpeg() -> Path:
    """Where it is, once it's here. Never one from somewhere else on this Mac: that may be anything."""
    return FOLDER / f"ffmpeg-{FFMPEG_VERSION}-{FFMPEG_SHA256[:12]}" / "ffmpeg"


def bring_ffmpeg(check: bool = False, say=print) -> Path:
    here = ffmpeg()
    if here.exists() and (not check or downloads.sha256(here) == FFMPEG_SHA256):
        return here
    say("Downloading ffmpeg (about 23 MB)...")
    package, part = here.with_name("package.zip"), here.with_name("ffmpeg.part")
    try:
        downloads.fetch(FFMPEG_FROM, FFMPEG_PACKAGE, package, 100_000_000)
        try:
            with zipfile.ZipFile(package) as z, z.open(FFMPEG_INSIDE) as there, \
                    open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700), "wb") as out:
                shutil.copyfileobj(there, out)
            if downloads.sha256(part) != FFMPEG_SHA256:
                raise downloads.Failed("wasn't the file it should be inside its package, so it wasn't used")
            os.replace(part, here)
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            raise downloads.Failed(f"couldn't be put on this Mac ({type(e).__name__})") from None
    except downloads.Failed as e:
        raise downloads.Failed(f"ffmpeg {e}") from None
    finally:
        part.unlink(missing_ok=True)
        if here.exists():                     # else a half-finished download stays, to go on from
            package.unlink(missing_ok=True)
    return here


def missing() -> bool:
    """Whether any file the settings call for isn't here. It only looks."""
    cfg = config.load()
    want = [_voice_folder() / name for name in SPEAKING]
    want += [_voice_folder() / "voices" / f"{v}.pt" for v in (cfg["voice"] or DEFAULT_VOICE).split(",") if v in VOICES]
    if cfg["stt_model"] in LISTENING:
        want += [_listening_folder(cfg["stt_model"]) / name for name in LISTENING[cfg["stt_model"]][1]]
    if cfg["elevenlabs"]["enabled"]:
        want.append(ffmpeg())
    return not all(f.exists() for f in want)


def clear_old() -> None:
    """Takes away the versions an update has moved on from."""
    now = {_voice_folder(), ffmpeg().parent, *map(_listening_folder, LISTENING)}
    for folder in FOLDER.iterdir():
        if folder not in now and folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__.split("\n\n")[-1])
        return 2
    cfg = config.load()
    try:
        listening(cfg["stt_model"], check=True)
        speaking(check=True)
        for one in dict.fromkeys((cfg["voice"], *SAMPLES)):
            voice(one, check=True)
        if cfg["elevenlabs"]["enabled"]:
            bring_ffmpeg(check=True)
        clear_old()
    except (downloads.Failed, OSError) as e:
        print(f"The speech models aren't all here: {e}.")
        return 1
    print("The speech models are here, and each is the file it should be.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
