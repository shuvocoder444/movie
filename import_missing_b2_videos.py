import os
import re
import json
import sqlite3
import datetime

def import_missing():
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

    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    c.execute('SELECT id FROM movies_movie')
    existing_ids = set(r[0] for r in c.fetchall())

    missing_ids = sorted(list(b2_videos - existing_ids))
    print(f"Found {len(missing_ids)} B2 video IDs not in DB.")

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    inserted = 0
    for mid in missing_ids:
        title = f"IndiMusic Premiere #{mid}"
        slug = f"indimusic-premiere-{mid}"
        cat_name = "Indie"
        has_poster = 1 if mid in b2_posters else 0
        desc = "Exclusive independent music video streamed in high definition directly via IndiMusic TV network."

        c.execute("""
            INSERT INTO movies_movie (
                id, title, slug, category_name, tags, description,
                duration, created_at, views, rating, rating_count,
                comments_count, is_featured, status, source, video_data,
                youtube_id, poster_url, has_video, has_b2_video, has_b2_poster
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            mid, title, slug, cat_name, "indie, music video, indimusic tv", desc,
            180000, now, 250, 5.0, 1,
            0, 0, "approved", "", "",
            "", "", 1, 1, has_poster
        ))
        inserted += 1

    conn.commit()
    print(f"Successfully inserted {inserted} new movies into DB.")

    c.execute("SELECT COUNT(id) FROM movies_movie WHERE has_video = 1")
    total_playable = c.fetchone()[0]
    c.execute("SELECT COUNT(id) FROM movies_movie WHERE has_b2_video = 1")
    total_b2 = c.fetchone()[0]
    c.execute("SELECT COUNT(id) FROM movies_movie")
    total_all = c.fetchone()[0]

    print(f"Database Stats Now:")
    print(f"  Total Movies in DB: {total_all}")
    print(f"  Total Playable Videos: {total_playable}")
    print(f"  Total Backblaze B2 Videos: {total_b2}")

    conn.close()

if __name__ == '__main__':
    import_missing()

