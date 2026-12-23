import base64
import hashlib
import http.client
import json
import urllib.parse
import urllib.request
from django.core.cache import cache


def _b2_authorize():
    """Authorize with Backblaze B2 using the SiteSetting credentials."""
    from .models import SiteSetting
    setting = SiteSetting.load()
    key_id = setting.b2_key_id or ""
    app_key = setting.b2_application_key or ""
    auth_string = f"{key_id}:{app_key}"
    basic_auth = base64.b64encode(auth_string.encode("utf-8")).decode("utf-8")
    req = urllib.request.Request(
        "https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
        headers={"Authorization": f"Basic {basic_auth}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return setting, data


def upload_file_to_b2(file_obj, file_name, content_type="b2/x-auto"):
    """
    Upload a file object (Django UploadedFile, BytesIO, etc.) to the configured
    Backblaze B2 bucket using the B2 Native API.

    Files are stored under the exact ``file_name`` given. The site's streaming
    code expects videos as ``<movie_id>.mp4`` and posters as ``<movie_id>.jpg``.
    Returns the B2 JSON response (contains fileId, fileName, contentSha1, ...).
    """
    setting, auth = _b2_authorize()
    api_url = auth["apiUrl"]
    auth_token = auth["authorizationToken"]
    bucket_id = setting.b2_bucket_id or auth.get("allowed", {}).get("bucketId")
    if not bucket_id:
        raise Exception("Backblaze B2 bucket id is not configured.")

    # 1. Get a single-use upload URL
    req = urllib.request.Request(
        f"{api_url}/b2api/v2/b2_get_upload_url",
        data=json.dumps({"bucketId": bucket_id}).encode("utf-8"),
        headers={
            "Authorization": auth_token,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        upload_info = json.loads(resp.read().decode("utf-8"))
    upload_url = upload_info["uploadUrl"]
    upload_auth = upload_info["authorizationToken"]

    # 2. Compute SHA1 and size (B2 requires the SHA1 of the whole file)
    file_obj.seek(0)
    sha1 = hashlib.sha1()
    size = 0
    while True:
        chunk = file_obj.read(1024 * 1024)
        if not chunk:
            break
        sha1.update(chunk)
        size += len(chunk)
    file_obj.seek(0)

    # 3. Stream the upload body
    parsed = urllib.parse.urlparse(upload_url)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parsed.hostname, parsed.port, timeout=900)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    try:
        conn.putrequest("POST", path)
        conn.putheader("Authorization", upload_auth)
        conn.putheader("X-Bz-File-Name", urllib.parse.quote(file_name, safe=""))
        conn.putheader("Content-Type", content_type or "b2/x-auto")
        conn.putheader("X-Bz-Content-Sha1", sha1.hexdigest())
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        while True:
            chunk = file_obj.read(1024 * 1024)
            if not chunk:
                break
            conn.send(chunk)
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()

    if resp.status != 200:
        raise Exception(
            f"Backblaze B2 upload failed ({resp.status}): {body.decode('utf-8', 'ignore')[:400]}"
        )
    return json.loads(body.decode("utf-8"))


def delete_b2_file(file_name):
    """Best-effort delete of all versions of a file name from the B2 bucket."""
    try:
        setting, auth = _b2_authorize()
        api_url = auth["apiUrl"]
        auth_token = auth["authorizationToken"]
        bucket_id = setting.b2_bucket_id

        req = urllib.request.Request(
            f"{api_url}/b2api/v2/b2_list_file_versions",
            data=json.dumps({"bucketId": bucket_id, "prefix": file_name, "maxFileCount": 20}).encode("utf-8"),
            headers={"Authorization": auth_token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        for item in data.get("files", []):
            if item.get("fileName") != file_name:
                continue
            del_req = urllib.request.Request(
                f"{api_url}/b2api/v2/b2_delete_file_version",
                data=json.dumps({"fileName": file_name, "fileId": item["fileId"]}).encode("utf-8"),
                headers={"Authorization": auth_token, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(del_req, timeout=20) as del_resp:
                del_resp.read()
        return True
    except Exception as e:
        print(f"Backblaze B2 delete error: {e}")
        return False

def get_b2_download_token():
    """
    Retrieves or generates a cached Backblaze B2 download authorization token (valid 24h).
    Allows smooth HTML5 video streaming from the private IndiMusicTVAssets bucket.
    """
    cached_token = cache.get("b2_download_auth_token")
    if cached_token:
        return cached_token

    try:
        from .models import SiteSetting
        setting = SiteSetting.load()
        key_id = setting.b2_key_id or "005ae8312fcb01f0000000001"
        app_key = setting.b2_application_key or "K005NQSN0QMc0pGQRllCC95L6vfgCFI"
        bucket_id = setting.b2_bucket_id or "2a5e486371326f9cab10011f"

        auth_string = f"{key_id}:{app_key}"
        basic_auth = base64.b64encode(auth_string.encode("utf-8")).decode("utf-8")

        req = urllib.request.Request(
            "https://api.backblazeb2.com/b2api/v2/b2_authorize_account",
            headers={"Authorization": f"Basic {basic_auth}"}
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            api_url = data.get("apiUrl")
            auth_token = data.get("authorizationToken")
            download_url = data.get("downloadUrl", "https://f005.backblazeb2.com")

            # Update download url in setting if changed
            if setting.b2_download_url != download_url:
                setting.b2_download_url = download_url
                setting.save(update_fields=["b2_download_url"])

            # Request 24h download authorization for the whole bucket
            auth_req = urllib.request.Request(
                f"{api_url}/b2api/v2/b2_get_download_authorization",
                data=json.dumps({
                    "bucketId": bucket_id,
                    "fileNamePrefix": "",
                    "validDurationInSeconds": 86400
                }).encode("utf-8"),
                headers={
                    "Authorization": auth_token,
                    "Content-Type": "application/json"
                }
            )
            with urllib.request.urlopen(auth_req, timeout=8) as auth_resp:
                auth_data = json.loads(auth_resp.read().decode("utf-8"))
                down_token = auth_data.get("authorizationToken")
                if down_token:
                    # Cache token for 20 hours (72,000 seconds)
                    cache.set("b2_download_auth_token", down_token, timeout=72000)
                    return down_token
    except Exception as e:
        print(f"Backblaze B2 Auth Error: {e}")

    return ""

