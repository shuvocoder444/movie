import sqlite3

def run():
    conn = sqlite3.connect('db.sqlite3')
    c = conn.cursor()
    c.execute("""
        UPDATE movies_movie 
        SET title = "No Goodbyein' - Rose Ann Dimalanta", 
            slug = 'no-goodbyein-rose-ann-dimalanta', 
            is_featured = 1, 
            views = 850000 
        WHERE id = 3458
    """)
    conn.commit()
    print("Updated 3458 to 850,000 views and featured.")
    conn.close()

if __name__ == '__main__':
    run()
