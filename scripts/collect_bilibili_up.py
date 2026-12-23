#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Collect existing Bilibili captions for an uploader and locally transcribe gaps.

Only audio is downloaded for videos without captions. No video files are retained.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

UID_DEFAULT = "372403415"
SPACE_URL = "https://space.bilibili.com/{uid}/video"
SUBTITLE_EXTS = {".srt", ".vtt", ".ass", ".ssa", ".ttml", ".lrc"}


def log(message: str) -> None:
    print(message, flush=True)


def safe_name(value: str, limit: int = 100) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", value).strip(" ._")
    return (value or "untitled")[:limit]


def ytdlp_base(args: argparse.Namespace) -> list[str]:
    cmd = [sys.executable, "-m", "yt_dlp"]
    if args.cookies:
        cmd += ["--cookies", str(Path(args.cookies).expanduser().resolve())]
    elif args.cookies_from_browser:
        cmd += ["--cookies-from-browser", args.cookies_from_browser]
    try:
        import imageio_ffmpeg  # type: ignore
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        cmd += ["--ffmpeg-location", ffmpeg]
    except Exception:
        pass
    return cmd


def run_json(cmd: list[str], timeout: int = 180) -> dict[str, Any]:
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode != 0 and not result.stdout.strip():
        raise RuntimeError((result.stderr or "yt-dlp failed")[-1500:])
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("yt-dlp did not return valid JSON: " + (result.stderr or result.stdout)[-1000:]) from exc


def item_url(item: dict[str, Any]) -> str | None:
    url = item.get("webpage_url") or item.get("original_url") or item.get("url")
    ident = str(item.get("id") or "")
    if not url:
        match = re.fullmatch(r"(BV[A-Za-z0-9]+)(?:_p(\d+))?", ident)
        if match:
            base = f"https://www.bilibili.com/video/{match.group(1)}/"
            return base + (f"?p={match.group(2)}" if match.group(2) else "")
    text = str(url) if url else ""
    if text.startswith("BV"):
        match = re.fullmatch(r"(BV[A-Za-z0-9]+)(?:_p(\d+))?", text)
        if match:
            base = f"https://www.bilibili.com/video/{match.group(1)}/"
            return base + (f"?p={match.group(2)}" if match.group(2) else "")
    part_url = re.search(r"/video/(BV[A-Za-z0-9]+)_p(\d+)(?:/|$)", text)
    if part_url:
        return f"https://www.bilibili.com/video/{part_url.group(1)}/?p={part_url.group(2)}"
    if text.startswith("//"):
        return "https:" + text
    return text or None


def flatten_playlist(data: dict[str, Any], args: argparse.Namespace, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 4:
        return []
    entries = data.get("entries")
    if not entries:
        return [data] if item_url(data) else []
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("_type") == "playlist" or (entry.get("url") and "/lists/" in str(entry.get("url"))):
            nested_url = item_url(entry)
            if nested_url:
                try:
                    nested = run_json(ytdlp_base(args) + ["--flat-playlist", "--dump-single-json", "--yes-playlist", "--no-warnings", nested_url])
                    out.extend(flatten_playlist(nested, args, depth + 1))
                except Exception as exc:
                    log(f"[WARN] Collection listing failed: {nested_url}: {exc}")
        elif item_url(entry):
            out.append(entry)
    return out


def fetch_space_items(uid: str, args: argparse.Namespace) -> list[dict[str, Any]]:
    url = SPACE_URL.format(uid=uid)
    log(f"[1/4] Reading uploader archive: {url}")
    data = run_json(ytdlp_base(args) + ["--flat-playlist", "--dump-single-json", "--yes-playlist", "--ignore-errors", "--no-warnings", url], timeout=600)
    items = flatten_playlist(data, args)
    dedup: dict[str, dict[str, Any]] = {}
    for item in items:
        link = item_url(item)
        ident = str(item.get("id") or link or "")
        if link and ident not in dedup:
            item["_url"] = link
            dedup[ident] = item
    result = list(dedup.values())
    if args.limit:
        result = result[: args.limit]
    log(f"    Found {len(result)} archive entries")
    return result


def expand_pages(item: dict[str, Any], args: argparse.Namespace) -> list[dict[str, Any]]:
    url = item.get("_url") or item_url(item)
    if not url:
        return []
    try:
        data = run_json(ytdlp_base(args) + ["--flat-playlist", "--dump-single-json", "--yes-playlist", "--ignore-errors", "--no-warnings", url], timeout=180)
        pages = [x for x in (data.get("entries") or []) if isinstance(x, dict) and item_url(x)]
        if pages:
            return pages
    except Exception as exc:
        log(f"    [WARN] Could not expand multi-part video; trying main URL: {exc}")
    return [{**item, "_url": url}]


def normalize_subtitle(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() == ".vtt":
        text = re.sub(r"^WEBVTT[^\n]*\n", "", text, flags=re.I)
    if path.suffix.lower() in {".ass", ".ssa"}:
        rows = []
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                parts = line.split(",", 9)
                if len(parts) == 10:
                    rows.append(parts[-1].replace("\\N", " ").replace("{\\i1}", "").replace("{\\i0}", ""))
        return "\n".join(rows).strip()
    cleaned: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.upper() == "WEBVTT" or line.startswith("NOTE"):
            continue
        if re.fullmatch(r"\d+", line):
            continue
        if "-->" in line:
            continue
        if re.fullmatch(r"[\w-]+", line) and line.lower() in {"kind", "captions", "metadata"}:
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def write_existing_caption_files(files: list[Path], transcript_dir: Path, meta: dict[str, Any]) -> list[Path]:
    out_files: list[Path] = []
    for source in files:
        text = normalize_subtitle(source)
        if not text:
            continue
        lang_match = re.search(r"\.([A-Za-z0-9_-]+)\.(?:srt|vtt|ass|ssa|ttml|lrc)$", source.name, re.I)
        lang = lang_match.group(1) if lang_match else "caption"
        target = transcript_dir / f"{safe_name(meta['item_key'])}_{safe_name(lang)}.md"
        title = meta.get("title") or meta["bvid"]
        target.write_text(
            f"# {title}\n\n"
            f"> 视频：{meta['url']}\n> UP 主 UID：{meta['uid']}\n"
            f"> 字幕来源：Bilibili 已有字幕（语言标识：{lang}）\n\n"
            f"## 字幕正文\n\n{text}\n",
            encoding="utf-8",
        )
        out_files.append(target)
    return out_files


def format_srt_time(seconds: float) -> str:
    ms = max(0, int(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def get_whisper_model(model_name: str):
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise RuntimeError("ASR fallback needs faster-whisper. Run: py -m pip install -r requirements.txt") from exc
    try:
        log(f"    Loading ASR model {model_name} on CUDA...")
        return WhisperModel(model_name, device="cuda", compute_type="float16")
    except Exception as exc:
        log(f"    CUDA unavailable ({exc}); falling back to CPU int8")
        return WhisperModel(model_name, device="cpu", compute_type="int8")


def transcribe_audio(audio: Path, model: Any, meta: dict[str, Any], transcript_dir: Path) -> Path:
    segments, info = model.transcribe(str(audio), language=None, vad_filter=True, beam_size=5)
    rows: list[str] = []
    plain: list[str] = []
    for index, seg in enumerate(segments, 1):
        phrase = (seg.text or "").strip()
        if not phrase:
            continue
        rows.extend([str(index), f"{format_srt_time(seg.start)} --> {format_srt_time(seg.end)}", phrase, ""])
        plain.append(phrase)
    if not plain:
        raise RuntimeError("ASR returned no speech segments")
    stem = safe_name(meta["item_key"])
    (transcript_dir / f"{stem}.srt").write_text("\n".join(rows), encoding="utf-8")
    target = transcript_dir / f"{stem}_AI转写.md"
    target.write_text(
        f"# {meta.get('title') or meta['bvid']}\n\n"
        f"> 视频：{meta['url']}\n> UP 主 UID：{meta['uid']}\n"
        f"> 字幕来源：本地 faster-whisper 转写（语言检测：{getattr(info, 'language', 'unknown')}）\n"
        f"> 注意：这是 ASR 识别结果，可能存在专有名词、标点及分段错误。\n\n"
        f"## 完整口播\n\n" + "\n".join(plain) + "\n",
        encoding="utf-8",
    )
    return target


def get_item_meta(item: dict[str, Any], uid: str) -> dict[str, Any]:
    url = item.get("_url") or item_url(item) or ""
    raw_id = str(item.get("id") or "")
    m = re.search(r"BV[A-Za-z0-9]+", url + " " + raw_id)
    bvid = m.group(0) if m else safe_name(raw_id or url, 40)
    part_match = re.search(r"_p(\d+)$", raw_id) or re.search(r"[?&]p=(\d+)", url)
    item_key = bvid + (f"_p{part_match.group(1)}" if part_match else "")
    return {
        "uid": uid,
        "bvid": bvid,
        "item_key": item_key,
        "title": str(item.get("title") or item_key),
        "url": url,
        "upload_date": str(item.get("upload_date") or item.get("timestamp") or ""),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Download existing Bilibili captions; use local ASR only when absent.")
    parser.add_argument("--uid", default=UID_DEFAULT)
    parser.add_argument("--out", default=f"data/up_{UID_DEFAULT}")
    parser.add_argument("--cookies", help="Netscape-format cookies file; never commit this file")
    parser.add_argument("--cookies-from-browser", default="chrome", help="Browser cookie source, e.g. chrome, edge, firefox; use empty string to disable")
    parser.add_argument("--asr-model", default="medium", help="faster-whisper model, e.g. small, medium, large-v3-turbo")
    parser.add_argument("--no-asr", action="store_true", help="Only download existing captions; do not transcribe gaps")
    parser.add_argument("--limit", type=int, default=0, help="Optional test limit; 0 means all videos")
    parser.add_argument("--delay", type=float, default=1.5, help="Delay between Bilibili requests")
    parser.add_argument("--push", action="store_true", help="Commit and push generated text data to the current private Git repository")
    args = parser.parse_args()
    if args.cookies_from_browser == "":
        args.cookies_from_browser = None

    if shutil.which("yt-dlp") is None:
        try:
            subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], check=True, capture_output=True)
        except Exception:
            log("[ERROR] yt-dlp is missing. Run: py -m pip install -r requirements.txt")
            return 2

    root = Path(args.out)
    subtitles_dir = root / "subtitles"
    transcripts_dir = root / "transcripts"
    temp_dir = root / "_tmp"
    for folder in (subtitles_dir, transcripts_dir, temp_dir):
        folder.mkdir(parents=True, exist_ok=True)

    try:
        items = fetch_space_items(args.uid, args)
    except Exception as exc:
        log(f"[ERROR] Could not enumerate uploader videos: {exc}")
        return 3
    if not items:
        log("[ERROR] No videos were returned. Check network, UID, cookies, or Bilibili rate limits.")
        return 4

    manifest: list[dict[str, str]] = []
    transcript_model = None
    all_index: list[tuple[str, str, str, Path]] = []
    processed = 0
    log("[2/4] Collecting existing captions; ASR will only be used for missing captions.")

    for archive_index, archive_item in enumerate(items, 1):
        pages = expand_pages(archive_item, args)
        if not pages:
            pages = [archive_item]
        for page_index, page in enumerate(pages, 1):
            meta = get_item_meta(page, args.uid)
            if not meta["url"]:
                continue
            processed += 1
            video_key = meta["bvid"]
            page_title = meta["title"]
            log(f"\n[{archive_index}/{len(items)} | part {page_index}/{len(pages)}] {page_title[:75]} ({video_key})")

            video_dir = subtitles_dir / safe_name(meta["item_key"])
            video_dir.mkdir(parents=True, exist_ok=True)
            cmd = ytdlp_base(args) + [
                "--skip-download", "--write-subs", "--write-auto-subs", "--all-subs",
                "--sub-format", "srt/best", "--convert-subs", "srt", "--no-warnings", "--no-progress",
                "--no-playlist", "-o", str(video_dir / "%(id)s.%(ext)s"), meta["url"],
            ]
            caption_query_error = ""
            try:
                caption_result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                if caption_result.returncode != 0:
                    detail = (caption_result.stderr or caption_result.stdout or "yt-dlp returned a non-zero exit code")[-900:]
                    lower_detail = detail.lower()
                    no_caption_markers = ("there are no subtitles", "no subtitles for the requested languages", "no subtitles are available")
                    if not any(marker in lower_detail for marker in no_caption_markers):
                        caption_query_error = detail
            except subprocess.TimeoutExpired:
                caption_query_error = "Caption request timed out"
                log("    [WARN] Caption request timed out")
            subtitle_files = sorted(p for p in video_dir.iterdir() if p.is_file() and p.suffix.lower() in SUBTITLE_EXTS)
            if subtitle_files:
                made = write_existing_caption_files(subtitle_files, transcripts_dir, meta)
                log(f"    [CAPTION] Available subtitle track(s): {len(subtitle_files)}")
                for md in made:
                    all_index.append((meta["upload_date"], meta["title"], meta["url"], md))
                status = "existing_caption"
                source = "Bilibili caption API via yt-dlp"
                files = ";".join(str(x.relative_to(root)) for x in [*subtitle_files, *made])
                error = ""
            elif caption_query_error:
                status, source, files, error = "caption_query_failed", "", "", caption_query_error
                log("    [CAPTION QUERY FAILED] Not assuming this means the video has no captions; retry later.")
            elif args.no_asr:
                status, source, files, error = "no_caption", "", "", "ASR disabled"
                log("    [NO CAPTION] No existing subtitle track")
            else:
                cached_md = transcripts_dir / f"{safe_name(meta['item_key'])}_AI转写.md"
                cached_srt = transcripts_dir / f"{safe_name(meta['item_key'])}.srt"
                if cached_md.exists() and cached_srt.exists():
                    status, source, error = "ai_transcribed", "faster-whisper (cached)", ""
                    files = str(cached_md.relative_to(root)) + ";" + str(cached_srt.relative_to(root))
                    all_index.append((meta["upload_date"], meta["title"], meta["url"], cached_md))
                    log("    [ASR] Reusing prior local transcription")
                else:
                    status, source, files, error = "asr_pending", "faster-whisper", "", ""
                    try:
                        if transcript_model is None:
                            transcript_model = get_whisper_model(args.asr_model)
                        with tempfile.TemporaryDirectory(prefix="bili_audio_", dir=temp_dir) as tmp:
                            tmp_path = Path(tmp)
                            audio_cmd = ytdlp_base(args) + [
                                "--extract-audio", "--audio-format", "wav", "--no-playlist", "--no-warnings", "--no-progress",
                                "-o", str(tmp_path / "%(id)s.%(ext)s"), meta["url"],
                            ]
                            subprocess.run(audio_cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
                            audio_files = list(tmp_path.glob("*.wav"))
                            if not audio_files:
                                raise RuntimeError("Audio extraction completed but no WAV was produced")
                            md = transcribe_audio(audio_files[0], transcript_model, meta, transcripts_dir)
                        status = "ai_transcribed"
                        files = str(md.relative_to(root)) + ";" + str((transcripts_dir / f"{safe_name(meta['item_key'])}.srt").relative_to(root))
                        error = ""
                        all_index.append((meta["upload_date"], meta["title"], meta["url"], md))
                        log("    [ASR] Local AI transcription saved")
                    except Exception as exc:
                        status = "failed"
                        error = str(exc)[:500]
                        log(f"    [FAILED] {error}")
            manifest.append({
                "uid": args.uid, "bvid": meta["bvid"], "item_key": meta["item_key"], "title": meta["title"], "upload_date": meta["upload_date"],
                "url": meta["url"], "status": status, "source": source, "files": files, "error": error,
            })
            time.sleep(max(0.0, args.delay))

    log("\n[3/4] Writing manifest and combined index...")
    manifest_path = root / "manifest.csv"
    with manifest_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["uid", "bvid", "item_key", "title", "upload_date", "url", "status", "source", "files", "error"])
        writer.writeheader()
        writer.writerows(manifest)

    all_index.sort(key=lambda x: (x[0], x[1]))
    combined = [f"# UP 主 {args.uid} 全部可用文稿", "", f"> 生成时间：{dt.datetime.now().isoformat(timespec='seconds')}", "> 本库包含 B 站已有字幕和无字幕视频的本地 AI 转写；请查看 manifest.csv 核对覆盖情况。", ""]
    for date, title, url, path in all_index:
        combined += [f"## {title}", "", f"- 发布日期/时间：{date}", f"- 视频：{url}", f"- 文稿文件：{path.relative_to(root).as_posix()}", "", path.read_text(encoding="utf-8"), "", "---", ""]
    (root / "ALL_TRANSCRIPTS.md").write_text("\n".join(combined), encoding="utf-8")
    summary = {}
    for row in manifest:
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    (root / "collection_summary.json").write_text(json.dumps({"uid": args.uid, "archive_entries": len(items), "processed_parts": processed, "counts": summary}, ensure_ascii=False, indent=2), encoding="utf-8")

    log("[4/4] Collection finished")
    log(f"    Archive entries: {len(items)}; processed parts: {processed}")
    for key, value in sorted(summary.items()):
        log(f"    {key}: {value}")
    log(f"    Output: {root.resolve()}")

    if args.push:
        try:
            subprocess.run(["git", "add", str(root)], check=True)
            diff = subprocess.run(["git", "diff", "--cached", "--quiet"])
            if diff.returncode != 0:
                subprocess.run(["git", "commit", "-m", f"Add Bilibili transcripts for UP {args.uid}"], check=True)
                subprocess.run(["git", "push"], check=True)
                log("    Pushed generated text artifacts to the configured remote.")
            else:
                log("    No new changes to push.")
        except Exception as exc:
            log(f"[WARN] Auto-push failed. Files remain locally: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
