import urllib.request
import re

req = urllib.request.Request('https://indimusic.tv/movies/rad-trio-ngb-master-h264-25mbps-2k-no-isrc/', headers={'User-Agent': 'Mozilla/5.0'})
with urllib.request.urlopen(req) as resp:
    html = resp.read().decode('utf-8', errors='ignore')

m = re.search(r'https://f005\.backblazeb2\.com/file/IndiMusicTVAssets/3458\.mp4\?[^\"]+', html)
if m:
    video_url = m.group(0)
    print("Found video URL:", video_url)
    
    v_req = urllib.request.Request(video_url, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
        'Range': 'bytes=0-1024',
        'Origin': 'https://indimusic.tv',
        'Referer': 'https://indimusic.tv/'
    })
    try:
        with urllib.request.urlopen(v_req) as v_resp:
            print("Video stream HTTP Status:", v_resp.status)
            for k, v in v_resp.headers.items():
                print(f"  {k}: {v}")
            data = v_resp.read(512)
            print("Read bytes:", len(data), "First 32 bytes:", data[:32])
    except urllib.error.HTTPError as e:
        print("HTTP Error requesting video stream:", e.code, e.reason)
        print("Error response:", e.read().decode('utf-8', errors='ignore'))
    except Exception as e:
        print("Error requesting video stream:", e)
else:
    print("Video URL not found in HTML!")
