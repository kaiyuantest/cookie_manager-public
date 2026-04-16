from pathlib import Path
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

specs = [
    ('app.py', 430, 560),
    ('app.py', 920, 1185),
    ('workers.py', 1, 260),
    ('browser.py', 1, 320),
]

for fn, start, end in specs:
    print(f'---{fn}:{start}-{end}---')
    lines = Path(fn).read_text(encoding='utf-8', errors='replace').splitlines()
    for i in range(start - 1, min(end, len(lines))):
        print(f'{i+1}:{lines[i]}')
