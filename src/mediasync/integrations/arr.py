"""Normalization of Radarr/Sonarr webhook payloads.

This module only parses metadata. It never opens the paths from a webhook.
"""
import os
import posixpath


def _identifier(value):
    if value in (None, "", 0, "0"):
        return None
    return str(value)


def _mapped_path(path, role):
    if not isinstance(path, str) or not path.startswith("/"):
        return None, "no_absolute_path"
    arr_root = os.getenv(
        f"MEDIASYNC_ARR_{role.upper()}_ROOT",
        "/data/biblioteca" if role == "library" else "/data/upgrade",
    )
    media_root = "/media/library" if role == "library" else "/media/upgrade"
    normalized_path = posixpath.normpath(path)
    normalized_root = posixpath.normpath(arr_root)
    try:
        relative = posixpath.relpath(normalized_path, normalized_root)
    except ValueError:
        return None, "outside_configured_root"
    if relative == ".." or relative.startswith("../"):
        return None, "outside_configured_root"
    mapped = posixpath.normpath(posixpath.join(media_root, relative))
    if posixpath.commonpath((mapped, media_root)) != media_root:
        return None, "outside_configured_root"
    return mapped, "mapped"


def _int_or_none(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _file_item(source_app, source_role, payload, file_data, media, episode=None):
    if not isinstance(file_data, dict) or not isinstance(media, dict):
        return None

    if source_app == "radarr":
        tmdb_id = _identifier(media.get("tmdbId"))
        imdb_id = _identifier(media.get("imdbId"))
        media_key = f"movie:tmdb:{tmdb_id}" if tmdb_id else (
            f"movie:imdb:{imdb_id}" if imdb_id else None
        )
        media_type = "movie"
        title = media.get("title")
        year = _int_or_none(media.get("year"))
        season_number = episode_number = episode_tvdb_id = None
    else:
        if not isinstance(episode, dict):
            return None
        series = media
        tvdb_id = _identifier(series.get("tvdbId"))
        tmdb_id = _identifier(series.get("tmdbId"))
        imdb_id = _identifier(series.get("imdbId"))
        series_key = (
            f"tvdb:{tvdb_id}" if tvdb_id else
            f"tmdb:{tmdb_id}" if tmdb_id else
            f"imdb:{imdb_id}" if imdb_id else None
        )
        season_number = _int_or_none(episode.get("seasonNumber"))
        episode_number = _int_or_none(episode.get("episodeNumber"))
        episode_tvdb_id = _identifier(episode.get("tvdbId"))
        if series_key and season_number is not None and episode_number is not None:
            media_key = f"episode:{series_key}:s{season_number:02d}e{episode_number:02d}"
        elif episode_tvdb_id:
            media_key = f"episode:tvdb:{episode_tvdb_id}"
        else:
            media_key = None
        media_type = "episode"
        title = series.get("title")
        year = _int_or_none(series.get("year"))

    if not media_key:
        return None

    media_info = file_data.get("mediaInfo") or {}
    if not isinstance(media_info, dict):
        media_info = {}
    arr_path = file_data.get("path")
    mapped_path, mapping_status = _mapped_path(arr_path, source_role)
    return {
        "source_app": source_app,
        "source_role": source_role,
        "event_type": str(payload.get("eventType") or "unknown"),
        "is_upgrade": bool(payload.get("isUpgrade", False)),
        "media_key": media_key,
        "media_type": media_type,
        "title": title,
        "year": year,
        "season_number": season_number,
        "episode_number": episode_number,
        "episode_tvdb_id": episode_tvdb_id,
        "arr_path": arr_path,
        "media_path": mapped_path,
        "path_mapping_status": mapping_status,
        "quality": file_data.get("quality"),
        "width": _int_or_none(media_info.get("width")),
        "height": _int_or_none(media_info.get("height")),
        "audio_languages": media_info.get("audioLanguages") or [],
        "subtitle_languages": media_info.get("subtitles") or [],
    }


def normalize_arr_payload(source_app, source_role, payload):
    """Return normalized media entries from an Arr webhook object."""
    if source_app not in {"radarr", "sonarr"} or source_role not in {"library", "upgrade"}:
        return []
    if payload.get("eventType") != "Download":
        return []

    if source_app == "radarr":
        item = _file_item(
            source_app, source_role, payload,
            payload.get("movieFile"), payload.get("movie"),
        )
        return [item] if item else []

    file_data = payload.get("episodeFile")
    series = payload.get("series")
    episodes = payload.get("episodes") or []
    if not isinstance(episodes, list):
        return []
    normalized = []
    for episode in episodes:
        item = _file_item(source_app, source_role, payload, file_data, series, episode)
        if item:
            normalized.append(item)
    return normalized
