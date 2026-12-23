import urllib.request
import re

req = urllib.request.Request('https://indimusic.tv/', headers={'User-Agent': 'Mozilla/5.0'})
with urllib.request.urlopen(req) as resp:
    html = resp.read().decode('utf-8', errors='ignore')

links = re.findall(r'href="(/movies/[a-zA-Z0-9_-]+/)"', html)
print('Total movie links found on homepage:', len(links))
unique_links = list(dict.fromkeys(links))
for l in unique_links[:20]:
    print(' ', l)

has_3458 = any('3458' in l or 'no-goodbyein' in l for l in links)
print("Is 3458 / no-goodbyein on homepage?", has_3458)
