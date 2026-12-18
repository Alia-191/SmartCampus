# Bundles index.html, three.min.js, campus_model.json and img/ into one file
# that opens by double-click with no internet: SmartCampus_Defense_offline.html
# Usage (from the project folder): python tools/build_offline.py
import base64, glob, os
s = open('index.html', encoding='utf-8').read()
for f in glob.glob('img/*.jpg') + glob.glob('img/*.webp'):
    mime = 'image/webp' if f.endswith('.webp') else 'image/jpeg'
    d = f'data:{mime};base64,' + base64.b64encode(open(f, 'rb').read()).decode()
    s = s.replace(f'src="{f}"', f'src="{d}"')
three = open('three.min.js', encoding='utf-8').read().replace('</script', '<\\/script')
model = open('campus_model.json', encoding='utf-8').read()
s = s.replace('<script src="three.min.js"></script>', '<script>' + three + '</script>\n<script>window.__MODEL=' + model + ';</script>')
open('SmartCampus_Defense_offline.html', 'w', encoding='utf-8').write(s)
print('wrote SmartCampus_Defense_offline.html')
