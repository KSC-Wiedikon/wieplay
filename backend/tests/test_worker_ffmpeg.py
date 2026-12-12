"""The worker's ffmpeg steps on a tiny generated clip (skipped without ffmpeg)."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, cast

import pytest

from wieplay.worker import ffmpeg, handlers
from wieplay.worker.client import ClaimedJob
from wieplay.worker.config import WorkerSettings

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def make_clip(path: Path, seconds: int, fps: int = 50) -> None:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate={fps}",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip


@pytest.fixture(scope="module")
def parts(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    root = tmp_path_factory.mktemp("clips")
    clips = [root / "C0001.MP4", root / "C0002.MP4"]
    make_clip(clips[0], 5)
    make_clip(clips[1], 3)
    return clips


def test_probe_reads_what_the_standard_needs(parts: list[Path]) -> None:
    probe = ffmpeg.probe(parts[0])
    assert (probe.width, probe.height, float(probe.fps)) == (640, 360, 50.0)
    assert probe.has_audio and probe.video_codec == "h264"
    assert 4900 <= probe.duration_ms <= 5100
    assert probe.capture["vfr"] is False


def test_probe_refuses_a_file_without_video(tmp_path: Path) -> None:
    text = tmp_path / "notes.mp4"
    text.write_text("not a video")
    with pytest.raises(ffmpeg.FfmpegError):
        ffmpeg.probe(text)


def test_split_files_become_one_hls_rendition(parts: list[Path], tmp_path: Path) -> None:
    concat = ffmpeg.concat_list([str(p) for p in parts], tmp_path / "in.ffconcat")
    out = tmp_path / "540p"
    out.mkdir()
    seen: list[float] = []
    ffmpeg.run(
        ffmpeg.hls_args(
            concat=concat, out_width=320, out_height=180, fps=25.0, video_kbps=400, max_kbps=600,
            audio_kbps=64, has_audio=True, segment_seconds=4, encoder="x264", threads=2,
            preset="ultrafast", vaapi_device="",
        ),
        duration_ms=8000, on_progress=seen.append, cancel=threading.Event(), cwd=out,
    )  # fmt: skip
    playlist = (out / "index.m3u8").read_text()
    segments = [line for line in playlist.splitlines() if line.startswith("seg_")]
    # 8 s in 4-second segments, plus at most a sliver where the audio runs a little longer.
    assert segments[:2] == ["seg_00000.m4s", "seg_00001.m4s"] and len(segments) <= 3
    assert playlist.count("#EXTINF:4.000000,") == 2
    assert '#EXT-X-MAP:URI="init.mp4"' in playlist
    # Read from the avcC box; "ultrafast" makes x264 fall back to Constrained Baseline (42c0).
    assert re.fullmatch(r"avc1\.[0-9a-f]{6},mp4a\.40\.2", ffmpeg.codecs_of(out / "init.mp4", True))
    assert ffmpeg.peak_bandwidth(out, playlist) > 0
    assert seen and seen[-1] > 0.5
    joined = ffmpeg.probe(out / "index.m3u8", camera=False)
    assert (joined.width, joined.height, float(joined.fps)) == (320, 180, 25.0)
    assert 7800 <= joined.duration_ms <= 8200


def test_thumbnails_and_poster(parts: list[Path], tmp_path: Path) -> None:
    concat = ffmpeg.concat_list([str(p) for p in parts], tmp_path / "in.ffconcat")
    out = tmp_path / "thumbs"
    out.mkdir()
    cancel = threading.Event()
    ffmpeg.run(
        ffmpeg.thumbs_args(concat=concat, interval_s=2, tile_w=160, tile_h=90, cols=2, rows=2),
        duration_ms=8000, on_progress=lambda _: None, cancel=cancel, cwd=out,
    )  # fmt: skip
    ffmpeg.run(
        ffmpeg.poster_args(source=parts[0], at_s=1.0),
        duration_ms=1, on_progress=lambda _: None, cancel=cancel, cwd=out,
    )  # fmt: skip
    sheets = sorted(p.name for p in out.glob("sprite_*.jpg"))
    assert sheets[0] == "sprite_001.jpg"
    assert ffmpeg.probe(out / "sprite_001.jpg", camera=False).width == 320  # 2 tiles of 160 px
    assert (out / "poster.jpg").stat().st_size > 0


def test_the_thumbnails_job_takes_the_poster_from_the_first_camera_file(
    parts: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeking inside the concat demuxer can fail ("could not seek to position"); the poster
    step then failed the thumbnails job and, after three attempts, the whole video."""
    raw = tmp_path / "raw"
    folder = raw / "vb-H3" / "video"
    folder.mkdir(parents=True)
    inputs = []
    for part in parts:
        shutil.copy(part, folder / part.name)
        inputs.append(str(folder / part.name))
    posters: list[Path] = []
    poster_args = ffmpeg.poster_args

    def spy(*, source: Path, at_s: float) -> list[str]:
        posters.append(source)
        return poster_args(source=source, at_s=at_s)

    uploaded: list[str] = []

    def upload(ctx: Any, directory: Path, prefix: str, names: list[str], base: float) -> int:
        uploaded.extend(names)
        return 0

    monkeypatch.setattr(ffmpeg, "poster_args", spy)
    monkeypatch.setattr(handlers, "_upload_dir", upload)
    settings = WorkerSettings(api_url="http://unused", work_dir=tmp_path / "work", raw_root=raw)
    job = ClaimedJob(
        id="job-1", kind="thumbs", video_id="video", attempt=1, checkpoint=None,
        params={"video_id": "video", "inputs": inputs, "duration_ms": 8000, "interval_s": 2,
                "cols": 2, "rows": 2, "tile_w": 160, "source": {"width": 640, "height": 360},
                "prefix": "media/video/thumbs/"},
    )  # fmt: skip
    ctx = handlers.Context(settings, cast(Any, None), job, threading.Event(), lambda p, m: None)
    result = handlers.HANDLERS["thumbs"](ctx)
    assert result["poster"] is True and "poster.jpg" in uploaded
    assert posters == [(folder / parts[0].name).resolve()]


def test_cancel_stops_ffmpeg(parts: list[Path], tmp_path: Path) -> None:
    concat = ffmpeg.concat_list([str(p) for p in parts], tmp_path / "in.ffconcat")
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ffmpeg.Cancelled):
        ffmpeg.run(
            ["-f", "concat", "-safe", "0", "-i", str(concat), "-f", "null", "-"],
            duration_ms=8000, on_progress=lambda _: None, cancel=cancel,
        )  # fmt: skip


def test_export_pieces_with_watermark_join_into_one_mp4(parts: list[Path], tmp_path: Path) -> None:
    silent = tmp_path / "silent.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=640x360:rate=25", "-t", "3", "-c:v", "libx264",
         "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(silent)],
        check=True,
    )  # fmt: skip
    watermark = tmp_path / "wm.txt"
    watermark.write_text("KSCW intern · Jo Trainer · 15.10.2026")
    cancel = threading.Event()
    names = []
    # The first piece crosses the join of the two camera files (4.0-6.0 s; the first is 5 s),
    # so it is cut as two pieces, as the worker does.
    cuts = [(parts[0], 4.0, 1.0, True), (parts[1], 0.0, 1.0, True), (silent, 0.5, 1.5, False)]
    for n, (source, start, length, audio) in enumerate(cuts):
        name = f"piece_{n}.mp4"
        ffmpeg.run(
            ffmpeg.export_piece_args(
                source=source, start_s=start, duration_s=length, has_audio=audio,
                watermark_file=watermark,
                font_file="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", output=name,
            ),
            duration_ms=int(length * 1000), on_progress=lambda _: None, cancel=cancel,
            cwd=tmp_path,
        )  # fmt: skip
        names.append(name)
    listing = tmp_path / "parts.ffconcat"
    listing.write_text("ffconcat version 1.0\n" + "".join(f"file '{n}'\n" for n in names))
    ffmpeg.run(
        ffmpeg.join_args(parts_list=listing, output="export.mp4"),
        duration_ms=3500, on_progress=lambda _: None, cancel=cancel, cwd=tmp_path,
    )  # fmt: skip
    result = ffmpeg.probe(tmp_path / "export.mp4", camera=False)
    # The average rate is a hair under 50: AAC priming makes the container a few ms longer.
    assert (result.width, result.height, round(float(result.fps))) == (1920, 1080, 50)
    assert result.has_audio
    assert 3300 <= result.duration_ms <= 3700
    joined = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(tmp_path / "export.mp4")],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert 172 <= int(joined) <= 175  # 3.5 s at 50 fps; at most a frame lost per cut


def test_parts_map_a_moment_to_its_camera_file(parts: list[Path]) -> None:
    """Seeks go into the camera file itself (the concat demuxer decodes from the start)."""
    lengths = [ffmpeg.probe_duration_s(p) for p in parts]
    assert all(length > 0 for length in lengths)
    split = ffmpeg.Parts([str(p) for p in parts])
    assert split.locate(0.0) == (parts[0], 0.0)
    source, offset = split.locate(lengths[0] + 0.5)
    assert source == parts[1] and offset == pytest.approx(0.5, abs=0.01)
    assert split.locate(-3.0) == (parts[0], 0.0)
    single = ffmpeg.Parts([str(parts[0])])
    assert single.locate(1.25) == (parts[0], 1.25)  # one file: no ffprobe needed
    with pytest.raises(ffmpeg.FfmpegError):
        ffmpeg.Parts([])


def test_a_whole_video_export_has_a_lower_bitrate_cap(tmp_path: Path) -> None:
    def args(maxrate: str | None) -> list[str]:
        return ffmpeg.export_piece_args(
            source=tmp_path / "a.mp4", start_s=0, duration_s=1, has_audio=True,
            watermark_file=tmp_path / "w.txt", font_file="f.ttf", output="o.mp4",
            maxrate=maxrate,
        )  # fmt: skip

    def rate(a: list[str]) -> tuple[str, str]:
        return a[a.index("-maxrate") + 1], a[a.index("-bufsize") + 1]

    assert rate(args(None)) == ("8M", "16M")
    assert rate(args("3M")) == ("3M", "6M")
