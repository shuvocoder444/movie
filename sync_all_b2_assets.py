import os
import re
import json
import sqlite3
import datetime

def sync_and_import():
    db_path = os.path.join(os.path.dirname(__file__), 'db.sqlite3')
    b2_file_path = os.path.join(os.path.dirname(__file__), 'b2_files.json')

    with open(b2_file_path, 'r', encoding='utf-8') as f:
        files = json.load(f)

    b2_videos = set()
    b2_posters = set()

    for fn in files:
        m = re.match(r'^(\d+)(_small|_small_2x)?\.([a-zA-Z0-9]+)$', fn)
        if m:
            mid = int(m.group(1))
            ext = m.group(3).lower()
            if ext in {'mp4', 'm4v', 'webm', 'ogv', 'flv', 'mp42'}:
                b2_videos.add(mid)
            elif ext in {'jpg', 'jpeg', 'png'}:
                b2_posters.add(mid)

    print(f"B2 Scan Results: {len(b2_videos)} video IDs, {len(b2_posters)} poster IDs found.")

    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # 1. Update existing movies
    c.execute("SELECT id, youtube_id, video_data FROM movies_movie")
    rows = c.fetchall()
    existing_ids = set()

    for mid, ytid, vdata in rows:
        existing_ids.add(mid)
        is_b2_vid = 1 if mid in b2_videos else 0
        is_b2_img = 1 if mid in b2_posters else 0
        has_yt = 1 if (ytid or vdata) else 0
        has_vid = 1 if (is_b2_vid or has_yt) else 0

        c.execute("""
            UPDATE movies_movie 
            SET has_b2_video = ?, has_b2_poster = ?, has_video = ?
            WHERE id = ?
        """, (is_b2_vid, is_b2_img, has_vid, mid))

    print(f"Updated {len(rows)} existing movies with fresh B2 flags.")

    # 2. Insert any remaining B2 video IDs that are not yet in DB
    missing_ids = sorted(list(b2_videos - existing_ids))
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    desc = "Exclusive independent music video streamed in high definition directly via IndiMusic TV network."

    for mid in missing_ids:
        title = f"IndiMusic Premiere #{mid}"
        slug = f"indimusic-premiere-{mid}"
        has_poster = 1 if mid in b2_posters else 0

        c.execute("""
            INSERT INTO movies_movie (
                id, title, slug, category_name, tags, description,
                duration, created_at, views, rating, rating_count,
                comments_count, is_featured, status, source, video_data,
                youtube_id, poster_url, has_video, has_b2_video, has_b2_poster
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, title, slug, "Indie", "indie, music video, indimusic tv", desc,
            180000, now, 350, 5.0, 1,
            0, 0, "approved", "", "",
            "", "", 1, 1, has_poster
        ))

    conn.commit()
    print(f"Inserted {len(missing_ids)} new B2 movies into DB.")

    # 3. Print final report
    c.execute("SELECT COUNT(id) FROM movies_movie WHERE has_video = 1")
    playable = c.fetchone()[0]
    c.execute("SELECT COUNT(id) FROM movies_movie WHERE has_b2_video = 1")
    b2_vids = c.fetchone()[0]
    c.execute("SELECT COUNT(id) FROM movies_movie WHERE has_b2_poster = 1")
    b2_posters_count = c.fetchone()[0]
    c.execute("SELECT COUNT(id) FROM movies_movie")
    total = c.fetchone()[0]

    print("\n--- FINAL STATS ---")
    print(f"Total Movies in Database: {total}")
    print(f"Total Active Playable Videos: {playable}")
    print(f"Total Backblaze B2 Videos Live: {b2_vids}")
    print(f"Total Backblaze B2 Posters Live: {b2_posters_count}")

    # Check 3458 specifically
    c.execute("SELECT id, title, slug, has_video, has_b2_video, has_b2_poster FROM movies_movie WHERE id = 3458")
    m3458 = c.fetchone()
    print("\nMovie 3458 Check:", m3458)

    conn.close()

if __name__ == '__main__':
    sync_and_import()

