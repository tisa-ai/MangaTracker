#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Boting Manga Bot V3.0: Telegram commands, fuzzy catalog, durable local state.
This is an additive management component; it does NOT replace V2.2 scanner.
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

DATA = Path(os.getenv('MANGA_DATA_DIR', '.'))
CATALOG = DATA / 'manga_catalog.json'
TRACKED = DATA / 'manga_tracked.json'
OFFSET = DATA / 'telegram_offset.json'


def read_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8'))


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def normalize(s):
    s = unicodedata.normalize('NFKC', s).casefold()
    return re.sub(r'[\s\W_]+', '', s, flags=re.UNICODE)


def candidates(query, catalog):
    q = normalize(query)
    if not q:
        return []
    ranked = []
    for entry in catalog:
        names = [entry.get('title', '')] + entry.get('aliases', [])
        scores = []
        for name in names:
            n = normalize(name)
            if not n:
                continue
            if q == n:
                score = 1.0
            elif q in n or n in q:
                score = 0.87
            else:
                score = difflib.SequenceMatcher(None, q, n).ratio()
            scores.append(score)
        score = max(scores, default=0)
        if score >= 0.53:
            ranked.append((score, entry))
    return [entry for _, entry in sorted(ranked, key=lambda x: (-x[0], x[1].get('title', '')))[:5]]


def api(method, params):
    token = os.environ['TELEGRAM_BOT_TOKEN']
    url = 'https://api.telegram.org/bot' + token + '/' + method
    data = urllib.parse.urlencode(params).encode('utf-8')
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=25) as response:
        obj = json.load(response)
    if not obj.get('ok'):
        raise RuntimeError('Telegram API error: ' + str(obj.get('description')))
    return obj['result']


def send(chat_id, text):
    api('sendMessage', {'chat_id': chat_id, 'text': text[:4000]})


def handle(text, catalog, tracked):
    """Return (reply, changed). Only /confirm adds an exact catalog item."""
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].split('@')[0].lower() if parts else ''
    arg = parts[1].strip() if len(parts) > 1 else ''
    if cmd in ('/start', '/help'):
        return ('指令：\n/add 漫畫名稱：搜尋候選作品\n/confirm 作品ID：確認追蹤\n/list：追蹤清單\n/remove 作品ID：取消追蹤\n/search 漫畫名稱：搜尋\n注意：目前只搜尋已建檔的作品目錄。', False)
    if cmd == '/list':
        if not tracked:
            return ('目前沒有追蹤漫畫。', False)
        return ('追蹤清單：\n' + '\n'.join(f"• {x['title']}（{x['publisher']}） [{x['id']}]" for x in tracked.values()), False)
    if cmd in ('/add', '/search'):
        if not arg:
            return ('請輸入漫畫名稱，例如 /add 賈修', False)
        found = candidates(arg, catalog)
        if not found:
            return ('目前目錄找不到相近作品。可先將作品及官方來源加入 manga_catalog.json。', False)
        lines = ['可能的作品（請確認後加入）：']
        for x in found:
            lines.append(f"• {x['title']}｜{x['publisher']}｜ID: {x['id']}")
        lines.append('使用 /confirm 作品ID 加入追蹤。')
        return ('\n'.join(lines), False)
    if cmd == '/confirm':
        entry = next((x for x in catalog if x['id'] == arg), None)
        if entry is None:
            return ('找不到此作品 ID，請先使用 /add 搜尋。', False)
        if arg in tracked:
            return ('這部漫畫已在追蹤清單。', False)
        tracked[arg] = {'id': arg, 'title': entry['title'], 'publisher': entry['publisher'], 'source_url': entry.get('source_url', ''), 'adapter': entry.get('adapter', 'unconfigured')}
        return (f"已加入：{entry['title']}（{entry['publisher']}）。\n提醒：只有設定並驗證查詢模組後才會收到出版更新通知。", True)
    if cmd == '/remove':
        if arg in tracked:
            title = tracked.pop(arg)['title']
            return (f'已取消追蹤：{title}', True)
        return ('找不到此追蹤 ID。可用 /list 查看。', False)
    return ('不支援的指令。輸入 /help 查看操作方式。', False)


def run_poll():
    allowed = os.getenv('TELEGRAM_ALLOWED_CHAT_ID', '').strip()
    if not allowed:
        raise RuntimeError('Missing TELEGRAM_ALLOWED_CHAT_ID; refusing to accept public commands')
    catalog = read_json(CATALOG, [])
    tracked = read_json(TRACKED, {})
    offset = int(read_json(OFFSET, {'offset': 0}).get('offset', 0))
    updates = api('getUpdates', {'offset': offset, 'timeout': 0, 'limit': 100, 'allowed_updates': json.dumps(['message'])})
    for update in updates:
        update_id = int(update['update_id'])
        if update_id < offset:
            continue
        message = update.get('message', {})
        chat_id = str(message.get('chat', {}).get('id', ''))
        text = message.get('text', '')
        if chat_id == allowed and text.startswith('/'):
            reply, changed = handle(text, catalog, tracked)
            if changed:
                save_json(TRACKED, tracked)
            send(chat_id, reply)
        # Offset is advanced after each processed message; workflow commits it.
        offset = update_id + 1
        save_json(OFFSET, {'offset': offset})
    print(f'Processed {len(updates)} updates; offset={offset}; tracked={len(tracked)}')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['poll', 'test'], default='test')
    args = p.parse_args()
    if args.mode == 'poll':
        run_poll()
    else:
        sample = [{'id': 'tongli-gash2', 'title': '魔法少年賈修 II', 'publisher': '東立', 'aliases': ['賈修第二季', '賈修2'], 'adapter': 'legacy-v2.2'}]
        assert candidates('賈修第二季', sample)[0]['id'] == 'tongli-gash2'
        assert candidates('賈修第2季', sample)
        tracked = {}
        assert handle('/add 賈修', sample, tracked)[1] is False
        assert handle('/confirm tongli-gash2', sample, tracked)[1] is True
        assert handle('/confirm tongli-gash2', sample, tracked)[1] is False
        assert handle('/remove tongli-gash2', sample, tracked)[1] is True
        print('PASS: fuzzy search, confirm, duplicate, remove')

if __name__ == '__main__':
    main()
