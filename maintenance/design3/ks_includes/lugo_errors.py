import json, re
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name('lugo_errors.json').read_text(encoding='utf8'))

def identify(message):
    items = catalog()['items']
    codes = set(re.findall(r'\b[A-Z]+-\d{3,4}-\d{3}\b', message.upper()))
    if codes:
        return next((i for i in items if i['code'] in codes), None) if len(codes)==1 else None
    lines = [' '.join(t.split()).casefold() for t in message[:4096].splitlines() if t.strip()][:6]
    token = re.compile(r"%(?:\([^)]+\))?[-+0-9.]*[sdfiruxg]|\{[\w:.]*\}")
    for line in lines:
        line = re.sub(r"^(?:!!\s*|(?:mcu '[^']+' (?:reports )?shutdown|error|shutdown):\s*)+", "", line)
        hits = []
        for item in items:
            template = ' '.join(item['original'].split()).casefold()
            if not template:
                continue
            if line == template:
                hits.append((10000,item))
                continue
            parts = token.split(template)
            if len(parts)==1 or len(parts)>5 or sum(map(len,parts))<10:
                continue
            anchor = max(parts,key=len)
            if anchor not in line:
                continue
            pos = 0
            if not line.startswith(parts[0]) or not line.endswith(parts[-1]):
                continue
            for part in parts:
                index = line.find(part,pos)
                if index<0:
                    break
                pos=index+len(part)
            else:
                hits.append((sum(map(len,parts)),item))
        if hits:
            best=max(score for score,i in hits)
            chosen=[i for score,i in hits if score==best]
            return chosen[0] if len(chosen)==1 else None
    return None
