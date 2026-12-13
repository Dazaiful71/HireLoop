"""Download a resume from a link in an imported sheet (a Google Drive file shared publicly).

The server fetching URLs that came from a spreadsheet is a classic SSRF risk: a link like
http://169.254.169.254/... or http://localhost:6379 would make the server call its own internal
services. So only HTTPS links to Google Drive hosts are fetched, every redirect is checked against
the same list, and the download is capped at the upload size limit.
"""

import re
from urllib.parse import parse_qs, urlparse

import httpx

from .config import settings

ALLOWED_HOSTS = {"drive.google.com", "docs.google.com", "drive.usercontent.google.com"}
MAX_REDIRECTS = 5
_FILE_ID = re.compile(r"/d/([A-Za-z0-9_-]{10,})")


class DownloadError(Exception):
    pass


def direct_download_url(link: str) -> str:
    """Turn a Drive sharing link ("…/file/d/<id>/view", "…open?id=<id>") into a download URL."""
    parsed = urlparse(link.strip())
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise DownloadError("Only public Google Drive links (https://drive.google.com/...) can be downloaded")
    match = _FILE_ID.search(parsed.path)
    file_id = match.group(1) if match else (parse_qs(parsed.query).get("id") or [None])[0]
    if not file_id:
        raise DownloadError("This doesn't look like a link to a Google Drive file")
    return f"https://drive.google.com/uc?export=download&id={file_id}"


def _filename(response: httpx.Response) -> str:
    disposition = response.headers.get("content-disposition", "")
    match = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition)
    return match.group(1) if match else "resume.pdf"


def download_resume(link: str) -> tuple[bytes, str, str]:
    """Returns (bytes, filename, content type). Raises DownloadError with a reason a person can act on."""
    url = direct_download_url(link)
    limit = settings.max_upload_mb * 1024 * 1024
    with httpx.Client(follow_redirects=False, timeout=20) as client:
        for _ in range(MAX_REDIRECTS + 1):
            host = urlparse(url).hostname
            if urlparse(url).scheme != "https" or host not in ALLOWED_HOSTS:
                raise DownloadError("The link redirected somewhere other than Google Drive")
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = str(response.next_request.url) if response.next_request else ""
                    continue
                if response.status_code != 200:
                    raise DownloadError(f"Google Drive answered {response.status_code}. Is the file shared publicly?")
                content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if content_type == "text/html":
                    # A sign-in page or the "can't scan this file for viruses" page, not the file itself.
                    raise DownloadError("The link isn't a public file. Set sharing to 'Anyone with the link'.")
                data = b""
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise DownloadError(f"The file is larger than {settings.max_upload_mb} MB")
                return data, _filename(response), content_type
    raise DownloadError("Too many redirects")
