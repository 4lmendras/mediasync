"""Read-only Radarr/Sonarr catalog import used by the MediaSync dashboard."""
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from mediasync.integrations.arr import _mapped_path

logger = logging.getLogger(__name__)


class ArrApiError(RuntimeError):
    pass


def _get_json(base_url, api_key, path, query=None):
    url = base_url.rstrip("/") + "/api/v3/" + path.lstrip("/")
    if query:
        url += "?" + urlencode(query, doseq=True)
    request = Request(url, headers={"X-Api-Key": api_key, "Accept": "application/json"}, method="GET")
    try:
        with urlopen(request, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        detail = getattr(exc, "reason", None) or getattr(exc, "code", None) or str(exc)
        raise ArrApiError(f"GET {path}: {detail}") from exc


def _quality(value):
    if isinstance(value, dict):
        return (value.get("quality") or {}).get("name") or value.get("name") or ""
    return str(value or "")


def _series_identity(series, role):
    for key, prefix in (("tvdbId", "tvdb"), ("tmdbId", "tmdb"), ("imdbId", "imdb")):
        value = series.get(key)
        if value not in (None, "", 0, "0"):
            return f"{prefix}:{value}"
    return f"sonarr:{role}:{series.get('id')}"


def _media_info(file_data):
    info = file_data.get("mediaInfo") or {}
    return {
        "width": info.get("width"), "height": info.get("height"),
        "audio_languages": info.get("audioLanguages") or [],
        "subtitle_languages": info.get("subtitles") or [],
        "audio_codec": info.get("audioCodec"), "video_codec": info.get("videoCodec"),
    }


def _movie_catalog(base_url, api_key, role, repo):
    movies = _get_json(base_url, api_key, "movie")
    movie_ids = [movie["id"] for movie in movies if movie.get("id") is not None]
    files = []
    # Radarr requires at least one filter for /moviefile. The API accepts an
    # array of movieId values, fetched in bounded batches to keep URLs small.
    for offset in range(0, len(movie_ids), 100):
        files.extend(_get_json(base_url, api_key, "moviefile", {"movieId": movie_ids[offset:offset + 100]}))
    files_by_movie = {str(item.get("movieId")): item for item in files if item.get("movieId") is not None}
    result = []
    for movie in movies:
        tmdb = movie.get("tmdbId")
        imdb = movie.get("imdbId")
        stable_id = f"tmdb:{tmdb}" if tmdb else (f"imdb:{imdb}" if imdb else f"radarr:{role}:{movie.get('id')}")
        media_key = "movie:" + stable_id
        file_data = files_by_movie.get(str(movie.get("id"))) or {}
        info = _media_info(file_data)
        mapped_path, mapping_status = _mapped_path(file_data.get("path"), role)
        item = {
            "media_key": media_key, "media_type": "movie", "title": movie.get("title"),
            "year": movie.get("year"), "monitored": movie.get("monitored", False),
            "has_file": bool(file_data), "path": file_data.get("path"),
            "media_path": mapped_path, "path_mapping_status": mapping_status,
            "quality": _quality(file_data.get("quality")), **info,
            "instance_role": role,
        }
        result.append(item)
        if file_data:
            f = {key: file_data.get(key) for key in ("id", "path", "mediaInfo")}
            f["quality"] = item["quality"]
            minimal_movie = {key: movie.get(key) for key in ("tmdbId", "imdbId", "title", "year")}
            payload = {"eventType": "Download", "movie": minimal_movie, "movieFile": f, "isUpgrade": False}
            repo.record_arr_webhook("radarr", role, payload)
    return result


def _series_catalog(base_url, api_key, role, repo):
    series_items = _get_json(base_url, api_key, "series")
    episodes_by_series = {}
    all_episodes = _get_json(base_url, api_key, "episode", {"includeEpisodeFile": "true"})
    for episode in all_episodes:
        episodes_by_series.setdefault(str(episode.get("seriesId")), []).append(episode)
    result = []
    for series in series_items:
        parent_key = _series_identity(series, role)
        series_key = "series:" + parent_key
        episodes = episodes_by_series.get(str(series["id"]), [])
        result.append({
            "media_key": series_key, "media_type": "series", "title": series.get("title"),
            "year": series.get("year"), "monitored": series.get("monitored", False),
            "statistics": series.get("statistics") or {}, "instance_role": role,
        })
        for episode in episodes:
            season = int(episode.get("seasonNumber") or 0)
            number = int(episode.get("episodeNumber") or 0)
            media_key = f"episode:{parent_key}:s{season:02d}e{number:02d}"
            file_data = episode.get("episodeFile") or {}
            info = _media_info(file_data)
            mapped_path, mapping_status = _mapped_path(file_data.get("path"), role)
            result.append({
                "media_key": media_key, "media_type": "episode", "parent_key": series_key,
                "series_identity": parent_key, "series_title": series.get("title"),
                "title": episode.get("title"), "season_number": season,
                "episode_number": number, "air_date": episode.get("airDateUtc") or episode.get("airDate"),
                "monitored": episode.get("monitored", False), "has_file": bool(file_data),
                "path": file_data.get("path"), "media_path": mapped_path, "path_mapping_status": mapping_status,
                "quality": _quality(file_data.get("quality")),
                **info, "instance_role": role,
            })
            if file_data:
                f = {key: file_data.get(key) for key in ("id", "path", "mediaInfo")}
                f["quality"] = _quality(file_data.get("quality"))
                minimal_series = {key: series.get(key) for key in ("tvdbId", "tmdbId", "imdbId", "title", "year")}
                minimal_episode = {key: episode.get(key) for key in ("seasonNumber", "episodeNumber", "tvdbId")}
                payload = {"eventType": "Download", "series": minimal_series, "episodeFile": f, "episodes": [minimal_episode], "isUpgrade": False}
                repo.record_arr_webhook("sonarr", role, payload)
    return result


def sync_instance(instance_key, base_url, api_key, repo):
    app, role = instance_key.split(":", 1)
    logger.info("[INFO] Starting read-only catalog sync: instance=%s.", instance_key)
    _get_json(base_url, api_key, "system/status")
    items = _movie_catalog(base_url, api_key, role, repo) if app == "radarr" else _series_catalog(base_url, api_key, role, repo)
    repo.save_catalog_items(instance_key, items)
    logger.info("[INFO] Catalog sync completed: instance=%s items=%s.", instance_key, len(items))
    return len(items)
