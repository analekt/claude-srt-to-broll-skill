#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""srt-to-broll の道具箱。Python 3.9 以降の標準ライブラリと ffmpeg だけで動く。

  doctor                                   準備の確認
  inspect  XML [--prproj P] [--sequence 名前] -o project.json
  audio    project.json [--tracks 3,4] -o 音声.mp3
  cues     SRT [--from 秒 --to 秒] [--find 語] [--audio 音声.mp3]
  area     project.json -o DIR [--at 秒] [--rect x0,y0,x1,y1] [--caption-lines 1|2|0]
                               [--screenshot 画像 --picture x,y,w,h]
  stills   project.json plan.json -o DIR   候補の時刻のワイプ画像を取り出す
  page     plan.json --drafts DIR -o 候補.html
  place    project.json plan.json --movs DIR -o 新しい.xml [--track N] [--media-root 絶対パス]
  preview  plan.json --movs DIR --audio 音声.mp3 -o 確認用.mp4
  verify   project.json plan.json          貼り付けた後、図解が予定の時刻にあるかを照合する（先に inspect をやり直す）
  prores   DIR                             lossless の mkv を ProRes の mov に変える

結果は JSON で標準出力に出る。元の XML・prproj・素材は読むだけで、書き換えない。
"""
import argparse, base64, gzip, html, json, math, os, re, shutil, subprocess, sys, tempfile, time, unicodedata, uuid
import urllib.parse as up
import xml.etree.ElementTree as ET
from array import array

TICKS = 254016000000
IMG = ('.png', '.jpg', '.jpeg', '.psd', '.ai', '.tif', '.tiff', '.gif', '.webp', '.bmp')


def out(o):
    print(json.dumps(o, ensure_ascii=False, indent=1))
    sys.exit(1 if o.get('ok') is False else 0)


def fail(error, message, hint=''):
    out({'ok': False, 'error': error, 'message': message, 'hint': hint})


def run(cmd, **k):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **k)


def ff(args, hint='ffmpeg のメッセージを確かめる'):
    r = run(['ffmpeg', '-v', 'error', '-y'] + args)
    if r.returncode:
        fail('ffmpeg_failed', r.stderr.decode('utf-8', 'replace')[-600:], hint)


def visible(p, wait=2.5):
    """共有フォルダでは、書いた直後のファイルが1秒ほど見えないことがある。少し待って確かめる"""
    for _ in range(int(wait / 0.25)):
        if os.path.exists(p):
            return True
        time.sleep(0.25)
    return os.path.exists(p)


def load(p):
    for n in range(12):
        try:
            with open(p, encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            if n == 11:
                fail('not_found', 'ファイルがありません: ' + p, 'パスを確かめる')
            time.sleep(0.25)


def save(p, o):
    d = os.path.dirname(os.path.abspath(p))
    os.makedirs(d, exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(o, f, ensure_ascii=False, indent=1)


def clock(s):
    s = max(0, s)
    return '%02d:%02d' % (s // 60, s % 60) if s < 3600 else '%d:%02d:%02d' % (s // 3600, s // 60 % 60, s % 60)


def timecode(f, base, ntsc, df):
    """Premiere の表示と同じタイムコード。29.97/59.94 のドロップフレームにも対応"""
    if ntsc and df and base in (30, 60):
        drop = base // 15
        per10, per1 = base * 600 - drop * 9, base * 60 - drop
        d, m = divmod(f, per10)
        f += drop * 9 * d + (drop * ((m - drop) // per1) if m >= drop else 0)
    sep = ';' if ntsc and df else ':'
    return sep.join('%02d' % v for v in (f // (base * 3600), f // (base * 60) % 60, f // base % 60, f % base))


# ---------------------------------------------------------------- XML を読む
def local_path(url):
    """pathurl を、この環境で開けるパスにする。別の場所に見えているときは末尾から探す"""
    if not url:
        return None
    p = up.unquote(re.sub(r'^file://(localhost)?', '', url))
    if re.match(r'^/[A-Za-z]:', p):
        p = p[1:]
    return remap(p)


ROOTS = []


def remap(p):
    if not p or os.path.exists(p):
        return p
    parts = [x for x in p.split('/') if x]
    for root in ROOTS:
        for i in range(1, len(parts)):
            q = os.path.join(root, *parts[i:])
            for c in (q, unicodedata.normalize('NFC', q), unicodedata.normalize('NFD', q)):
                if os.path.exists(c):
                    return c
    return p


def read_xml(path):
    try:
        r = ET.parse(path).getroot()
    except ET.ParseError as e:
        fail('bad_xml', 'XML として読めません: %s' % e, 'Premiere で対象のシーケンスを選び、「Final Cut Pro XML」で書き出し直す')
    if r.tag != 'xmeml':
        fail('not_fcp7_xml', 'Final Cut Pro 7 形式の XML ではありません（%s）' % r.tag, '「ファイル > 書き出し > Final Cut Pro XML」で書き出した XML を渡す')
    return r


def rate(e):
    b = int(e.findtext('rate/timebase') or 30)
    n = (e.findtext('rate/ntsc') or 'FALSE').upper() == 'TRUE'
    return b, n


def sequences(r):
    return [s for s in r.iter('sequence') if s.findtext('name') and s.find('media') is not None]


def pick_sequence(r, name):
    S = sequences(r)
    if not S:
        fail('no_sequence', 'XML にシーケンスがありません', 'シーケンスを選んだ状態で書き出し直す')
    if name:
        for s in S:
            if s.findtext('name') == name:
                return s
        fail('no_sequence', '「%s」がありません' % name, '次から選ぶ: ' + '、'.join(s.findtext('name') for s in S))
    children = r.find('project/children')
    nested = {q.get('id') for s in S for q in s.iter('sequence') if q is not s}
    top = [s for s in S if s.get('id') not in nested] or S
    return max(top, key=lambda s: len(s.findall('media/audio/track/clipitem')) + len(s.findall('media/video/track/clipitem')))


def file_table(r):
    T = {}
    for f in r.iter('file'):
        if len(f) and f.get('id') not in T:
            T[f.get('id')] = {'name': f.findtext('name'), 'path': local_path(f.findtext('pathurl')), 'url': f.findtext('pathurl'),
                              'video': f.find('media/video') is not None, 'width': int(f.findtext('media/video/samplecharacteristics/width') or 0),
                              'height': int(f.findtext('media/video/samplecharacteristics/height') or 0)}
    return T


def clip_seconds(c, key, tick, base, ntsc):
    t = c.findtext(tick)
    if t and int(t) >= 0:
        return int(t) / TICKS
    return int(c.findtext(key) or 0) * (1001 / 1000 if ntsc else 1) / base


# ------------------------------------------------------------- prproj を読む
class Project:
    """prproj（gzip された XML）を読む。書式は公開されていないので、読めない項目は黙って飛ばす"""

    def __init__(self, path):
        raw = open(path, 'rb').read()
        self.root = ET.fromstring(gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw)
        self.o = {e.get('ObjectID'): e for e in self.root if e.get('ObjectID')}
        self.u = {e.get('ObjectUID'): e for e in self.root if e.get('ObjectUID')}

    def g(self, e):
        if e is None:
            return None
        return self.o.get(e.get('ObjectRef')) if e.get('ObjectRef') else self.u.get(e.get('ObjectURef'))

    def seqs(self, name=None):
        return [e for e in self.root if e.tag == 'Sequence' and (name is None or e.findtext('Name') == name)]

    def group(self, seq, kind):
        for tg in seq.iter('TrackGroup'):
            q = self.g(tg.find('Second'))
            if q is not None and q.tag == kind:
                return q
        return None

    def size(self, seq):
        q = self.group(seq, 'VideoTrackGroup')
        r = (q.findtext('.//FrameRect') if q is not None else None) or '0,0,1920,1080'
        a = [int(float(v)) for v in r.split(',')]
        return a[2] - a[0], a[3] - a[1]

    def items(self, seq, kind='Video'):
        q = self.group(seq, kind + 'TrackGroup')
        if q is None:
            return []
        L = []
        for n, t in enumerate(q.findall('.//Tracks/Track')):
            tr = self.g(t)
            if tr is None:
                continue
            for it in tr.iter('TrackItem'):
                i = self.g(it)
                if i is None or i.tag != kind + 'ClipTrackItem':
                    continue
                s, e = (int(i.findtext('.//TrackItem/' + k) or 0) / TICKS for k in ('Start', 'End'))
                sub = self.g(i.find('.//SubClip'))
                clip = self.g(sub.find('Clip')) if sub is not None else None
                src = self.g(clip.find('.//Source')) if clip is not None else None
                d = {'track': n + 1, 'start': s, 'end': e, 'name': (sub.findtext('Name') if sub is not None else '') or '', 'node': i,
                     'in': int((clip.findtext('.//InPoint') if clip is not None else 0) or 0) / TICKS,
                     'multicam': clip is not None and clip.findtext('.//IsMulticam') == 'true',
                     'angle': int((clip.findtext('.//SelectedTrackIndex') if clip is not None else 0) or 0), 'nest': None, 'path': None, 'size': None, 'sound': False}
                if src is not None and src.find('.//Sequence') is not None:
                    d['nest'] = self.g(src.find('.//Sequence'))
                elif src is not None and src.find('.//Media') is not None:
                    m = self.g(src.find('.//Media'))
                    if m is not None:
                        d['path'] = m.findtext('FilePath') or m.findtext('ActualMediaFilePath')
                        d['sound'] = m.find('AudioStream') is not None
                        v = self.g(m.find('VideoStream'))
                        if v is not None and v.findtext('FrameRect'):
                            a = [int(float(x)) for x in v.findtext('FrameRect').split(',')]
                            d['size'] = (a[2] - a[0], a[3] - a[1])
                L.append(d)
        return L

    def motion(self, item):
        """位置・拡大率・切り抜き。項目名は表示言語で変わるので、並び順で読む"""
        M = {'pos': (0.5, 0.5), 'scale': 1.0, 'anchor': (0.5, 0.5), 'crop': (0, 0, 0, 0), 'animated': False}
        chain = self.g(item['node'].find('.//Components'))
        for c in (chain.iter('Component') if chain is not None else []):
            q = self.g(c)
            if q is None or q.findtext('.//MatchName') != 'AE.ADBE Motion':
                continue
            P = [self.g(p) for p in q.findall('.//Params/Param')]

            def v(n, two=False):
                try:
                    s = P[n].findtext('StartKeyframe').split(',')[1]
                    return tuple(float(x) for x in s.split(':')) if two else float(s)
                except Exception:
                    return None
            M['animated'] = any(p is not None and (p.findtext('IsTimeVarying') == 'true' or (p.findtext('Keyframes') or '').count(';') > 1) for p in P[:2])
            M['pos'], M['anchor'] = v(0, True) or M['pos'], v(5, True) or M['anchor']
            M['scale'] = (v(1) or 100.0) / 100
            M['crop'] = tuple((v(n) or 0) / 100 for n in (7, 8, 9, 10))
        return M

    def leaves(self, item, frame, T=(1.0, 0.0, 0.0), clip=None, t0=None, depth=0):
        """item が画面のどこに、どの素材のどの範囲を映しているか。t0 は item 内の時刻（秒）"""
        if depth > 5:
            return []
        t = item['in'] + ((t0 if t0 is not None else item['start']) - item['start'])
        clip = clip or (0, 0) + tuple(frame)
        if item['multicam'] and item['nest'] is not None:
            q = [i for i in self.items(item['nest']) if i['track'] == item['angle'] + 1 and i['start'] <= t < i['end']]
            return [x for i in q for x in self.leaves(i, self.size(item['nest']), T, clip, t, depth + 1)]
        size = self.size(item['nest']) if item['nest'] is not None else item['size']
        if not size:
            return []
        m, (k, ox, oy) = self.motion(item), T
        s = k * m['scale']
        x = ox + k * m['pos'][0] * frame[0] - s * m['anchor'][0] * size[0]
        y = oy + k * m['pos'][1] * frame[1] - s * m['anchor'][1] * size[1]
        L, U, R, D = m['crop']
        r = (max(clip[0], x + s * L * size[0]), max(clip[1], y + s * U * size[1]), min(clip[2], x + s * (1 - R) * size[0]), min(clip[3], y + s * (1 - D) * size[1]))
        if r[2] - r[0] < 2 or r[3] - r[1] < 2:
            return []
        if item['nest'] is not None:
            q = [i for i in self.items(item['nest']) if i['start'] <= t < i['end']]
            return [z for i in q for z in self.leaves(i, size, (s, x, y), r, t, depth + 1)]
        return [{'rect': [round(v) for v in r], 'path': item['path'], 'time': t, 'animated': m['animated'],
                 'crop': [round((r[0] - x) / s), round((r[1] - y) / s), round((r[2] - r[0]) / s), round((r[3] - r[1]) / s)]}]


def is_wipe(L, frame, track=2):
    """画面の4割に満たない映像だけでできているものをワイプとみなす。
    いちばん下のトラックに1つだけある小さい映像は、解像度の低い本編なので除く"""
    A = frame[0] * frame[1]
    V = [x for x in L if x['path'] and not x['path'].lower().endswith(IMG)]
    return bool(V) and not (track == 1 and len(V) == 1) and all((x['rect'][2] - x['rect'][0]) * (x['rect'][3] - x['rect'][1]) < A * 0.4 for x in V)


def find_prproj(xml):
    d, c = os.path.dirname(os.path.abspath(xml)), []
    for _ in range(3):
        for root, dirs, files in os.walk(d):
            if root[len(d):].count(os.sep) >= 4:
                dirs[:] = []
            dirs[:] = [x for x in dirs if 'Auto-Save' not in x and not x.startswith('.') and x != 'node_modules']
            c += [os.path.join(root, f) for f in files if f.endswith('.prproj') and not f.startswith('._')]
        up1 = os.path.dirname(d)
        # ホームやディスクのいちばん上までは探しに行かない
        if c or up1 in ('/', d, '/Volumes', os.path.expanduser('~')) or os.path.dirname(up1) == '/Volumes':
            break
        d = up1
    return sorted(c, key=os.path.getmtime, reverse=True)


def cmd_inspect(a):
    ROOTS.extend(a.root or [])
    d = os.path.dirname(os.path.abspath(a.xml))
    for _ in range(3):
        ROOTS.append(d)
        d = os.path.dirname(d)
    r = read_xml(a.xml)
    s = pick_sequence(r, a.sequence)
    base, ntsc = rate(s)
    fps = (base * 1000, 1001) if ntsc else (base, 1)
    F = file_table(r)
    fmt = s.find('media/video/format/samplecharacteristics')
    W, H = (int(fmt.findtext('width')), int(fmt.findtext('height'))) if fmt is not None else (1920, 1080)
    P = {'ok': True, 'xml': os.path.abspath(a.xml), 'prproj': None,
         'sequence': {'name': s.findtext('name'), 'id': s.get('id'), 'timebase': base, 'ntsc': ntsc, 'df': (s.findtext('timecode/displayformat') or 'DF') == 'DF',
                      'fps': '%d/%d' % fps, 'frame': [W, H]},
         'graphics': [], 'wipes': [], 'audio_tracks': [], 'occupied': {}, 'warnings': [], 'next_steps': []}
    sec = lambda f: f * fps[1] / fps[0]
    end = 0
    # 音声
    for n, t in enumerate(s.findall('media/audio/track'), 1):
        C, names, skip = [], {}, 0
        for c in t.findall('clipitem'):
            b, e = int(c.findtext('start')), int(c.findtext('end'))
            f = F.get((c.find('file') if c.find('file') is not None else c).get('id'))
            if b < 0 or e < 0 or not f or not f['path']:
                skip += 1
                continue
            if (c.findtext('enabled') or 'TRUE') != 'TRUE':
                continue
            C.append([b, e, round(clip_seconds(c, 'in', 'pproTicksIn', *rate(c)), 6), f['path'], int(c.findtext('sourcetrack/trackindex') or 1)])
            names[f['name']] = names.get(f['name'], 0) + 1
            end = max(end, e)
        if C or skip:
            P['audio_tracks'].append({'track': n, 'files': names, 'external': bool(C) and not any(x['video'] for x in F.values() if x['name'] in names), 'skipped': skip, 'clips': C})
    # 映像（XML で分かる範囲）
    V = {}
    for n, t in enumerate(s.findall('media/video/track'), 1):
        V[n] = []
        for c in t.findall('clipitem') + t.findall('generatoritem'):
            b, e = int(c.findtext('start')), int(c.findtext('end'))
            f = F.get(c.find('file').get('id')) if c.find('file') is not None else None
            p = f['path'] if f else None
            if b >= 0 and e >= 0:
                end = max(end, e)
                V[n].append([b, e, c.findtext('name')])
            if (p or '').lower().endswith(IMG) or c.tag == 'generatoritem' or not p:
                P['graphics'].append({'track': n, 'start': round(sec(max(b, 0)), 2), 'end': round(sec(max(e, 0)), 2), 'name': c.findtext('name'), 'path': p})
    # prproj で補う。マルチカムとワイプは XML に出ないため
    cand = [a.prproj] if a.prproj else find_prproj(a.xml)
    pr = seq = None
    for c in cand[:4]:
        try:
            q = Project(c)
            m = q.seqs(P['sequence']['name'])
        except Exception as e:
            P['warnings'].append('prproj を読めませんでした（%s）: %s' % (os.path.basename(c), e))
            continue
        if m:
            pr, seq, P['prproj'] = q, max(m, key=lambda x: len(q.items(x))), os.path.abspath(c)
            break
    fr = lambda t: round(t * fps[0] / fps[1])
    if pr is None:
        P['warnings'].append('同じ名前のシーケンスを持つ prproj が見つからないので、マルチカムの区間と、ワイプの出る時刻は分かりません')
        P['next_steps'].append('--prproj で場所を指定するか、area に --screenshot か --rect を渡す')
        for n in V:
            P['occupied'][str(n)] = [[x[0], x[1], int(not any(g['track'] == n and g['name'] == x[2] for g in P['graphics']))] for x in V[n]]
        for q in sequences(r):  # ネストの中の小さい映像を手がかりにする
            fm = q.find('media/video/format/samplecharacteristics')
            if fm is None:
                continue
            w, h, L = int(fm.findtext('width')), int(fm.findtext('height')), []
            for n, t in enumerate(q.findall('media/video/track'), 1):
                for c in t.findall('clipitem'):
                    f = F.get(c.find('file').get('id')) if c.find('file') is not None else None
                    if not f or not f['width'] or (f['path'] or '').lower().endswith(IMG):
                        continue
                    v = {x.findtext('parameterid'): x.find('value') for x in c.iter('parameter')}
                    g = lambda k, z=0.0: float(v[k].text) if k in v and v[k] is not None and (v[k].text or '').strip() else z
                    sc = g('scale', 100) / 100
                    hx, vx = (float(v['center'].findtext(k) or 0) for k in ('horiz', 'vert')) if 'center' in v else (0, 0)
                    x, y = w / 2 + hx * f['width'] - sc * f['width'] / 2, h / 2 + vx * f['height'] - sc * f['height'] / 2
                    L.append({'path': f['path'], 'track': n, 'time': (int(c.findtext('start')), int(c.findtext('end'))),
                              'rect': [round(max(0, x + sc * f['width'] * g('leftcrop') / 100)), round(max(0, y + sc * f['height'] * g('topcrop') / 100)),
                                       round(min(w, x + sc * f['width'] * (1 - g('rightcrop') / 100))), round(min(h, y + sc * f['height'] * (1 - g('bottomcrop') / 100)))]})
            # ネストの中は全部でひと組、本編のシーケンスは同じ時刻に出ているものをひと組とみなす
            S = {}
            for z in L:
                S.setdefault(z['time'] if q is s else 0, []).append(z)
            for k, z in S.items():
                small = [x for x in z if is_wipe([x], (w, h), x['track'])]
                if q is not s and len(small) != len(z) or not small:
                    continue
                rects = [x['rect'] for x in small]
                have = next((x for x in P['wipes'] if x['rects'] == rects), None)
                if not have:
                    have = {'rects': rects, 'intervals': [], 'origin': q.findtext('name'), 'seconds': 0}
                    P['wipes'].append(have)
                if q is s and k[0] >= 0:
                    have['intervals'].append([round(sec(k[0]), 2), round(sec(k[1]), 2), small[0]['track']])
                    have['seconds'] = round(have['seconds'] + sec(k[1] - k[0]), 1)
        P['wipes'].sort(key=lambda x: -x['seconds'])
    else:
        frame = pr.size(seq)
        P['sequence']['frame'] = list(frame)
        items = pr.items(seq)
        for i in items:
            # 3つ目は、カメラの映像（ワイプを含む）なら 1、図版やロゴなら 0
            P['occupied'].setdefault(str(i['track']), []).append([fr(i['start']), fr(i['end']), int(i['nest'] is not None or i['multicam'] or i['sound'])])
            end = max(end, fr(i['end']))
        # 図版は prproj のほうが新しいので、そちらで置き換える。音の無い動画は、書き出した図解とみなす
        P['graphics'] = [{'track': i['track'], 'start': round(i['start'], 2), 'end': round(i['end'], 2), 'name': i['name'] or os.path.basename(i['path'] or ''), 'path': remap(i['path'])}
                         for i in sorted(items, key=lambda i: i['start']) if i['nest'] is None and not i['multicam'] and (not i['path'] or i['path'].lower().endswith(IMG) or not i['sound'])]
        G = {}
        for i in items:
            L = pr.leaves(i, frame)
            if not L or not is_wipe(L, frame, i['track']):
                continue
            key = json.dumps([x['rect'] for x in L])
            w = G.setdefault(key, {'rects': [x['rect'] for x in L], 'intervals': [], 'origin': i['name'], 'angle': i['angle'] if i['multicam'] else None, 'animated': any(x['animated'] for x in L)})
            w['intervals'].append([round(i['start'], 2), round(i['end'], 2), i['track']])
        for w in G.values():
            w['seconds'] = round(sum(e - b for b, e, _ in w['intervals']), 1)
        P['wipes'] = sorted(G.values(), key=lambda w: -w['seconds'])
        if any(w['animated'] for w in P['wipes']):
            P['warnings'].append('ワイプの位置にキーフレームがあり、最初の位置だけを読んでいます。画面で確かめてください')
        A = lambda n: sorted((fr(i['start']), fr(i['end'])) for i in pr.items(seq, 'Audio') if i['track'] == n)
        for t in P['audio_tracks']:
            if not t['skipped'] and sorted((c[0], c[1]) for c in t['clips']) != A(t['track']):
                P['warnings'].append('XML を書き出した後に編集が変わっています（音声トラック %d のカットが prproj と違う）' % t['track'])
                P['next_steps'].append('XML を書き出し直してもらう。古い XML のまま進めると、図解の時刻がずれる')
                break
    P['sequence']['duration'] = end
    P['sequence']['seconds'] = round(sec(end), 2)
    ext = [t['track'] for t in P['audio_tracks'] if t['external'] and not t['skipped']]
    P['speech_tracks'] = ext[:2] or [t['track'] for t in P['audio_tracks'] if t['clips']][:1]
    if not P['speech_tracks']:
        P['next_steps'].append('XML から音声を組み立てられない。Premiere から音声だけを mp3 で書き出してもらう')
    miss = sorted({c[3] for t in P['audio_tracks'] if t['track'] in P['speech_tracks'] for c in t['clips'] if not os.path.exists(c[3])})
    if miss:
        P['warnings'].append('音声の素材が見つかりません: ' + '、'.join(miss[:3]))
    save(a.o, P)
    out({'ok': True, 'file': a.o, 'sequence': P['sequence'], 'prproj': P['prproj'], 'speech_tracks': P['speech_tracks'],
         'audio_tracks': [{k: t[k] for k in ('track', 'files', 'external', 'skipped')} for t in P['audio_tracks']],
         'wipes': [dict(w, intervals=w['intervals'][:12]) for w in P['wipes'][:5]], 'graphics': P['graphics'],
         'video_tracks_used': {k: len(v) for k, v in P['occupied'].items()}, 'warnings': P['warnings'], 'next_steps': P['next_steps']})


# ------------------------------------------------------------------- 音声
def channel_map(path, idx):
    """XML の trackindex は、全ストリームのチャンネルを通しで数えた番号"""
    r = run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=channels', '-of', 'csv=p=0', path])
    ch = [int(x.strip(',')) for x in r.stdout.decode().split() if x.strip(',').isdigit()] or [1]
    n = idx - 1
    for s, c in enumerate(ch):
        if n < c:
            return s, n
        n -= c
    return 0, 0


def cmd_audio(a):
    P = load(a.project)
    want = [int(x) for x in a.tracks.split(',')] if a.tracks else P['speech_tracks']
    T = [t for n in want for t in P['audio_tracks'] if t['track'] == n and t['clips']]  # 指定した順に左、右
    if not T or len(T) > 2:
        fail('bad_tracks', '音声トラックは1本か2本を選びます', '話者ごとの外部マイクのトラックを --tracks 3,4 のように渡す。左右に1本ずつ割り当てる')
    n, d = (int(x) for x in P['sequence']['fps'].split('/'))
    R = 48000
    sp = lambda f: round(f * R * d / n)
    N = sp(P['sequence']['duration'])
    tmp = tempfile.mkdtemp(prefix='zukai-')
    try:
        ch = []
        for t in T:
            buf = bytearray(N * 2)
            for key in sorted({(c[3], c[4]) for c in t['clips']}):
                path, idx = key
                if not os.path.exists(path):
                    fail('missing_media', '素材がありません: ' + path, '外付けディスクの接続を確かめる。場所が違うときは inspect に --root を渡す')
                C = [c for c in t['clips'] if (c[3], c[4]) == key]
                t0, t1 = min(c[2] for c in C), max(c[2] + (c[1] - c[0]) * d / n for c in C)
                s, k = channel_map(path, idx)
                raw = os.path.join(tmp, 'a.raw')
                ff(['-ss', '%.6f' % t0, '-t', '%.6f' % (t1 - t0 + 0.1), '-i', path, '-map', '0:a:%d' % s, '-af', 'pan=mono|c0=c%d' % k, '-ar', str(R), '-f', 's16le', raw])
                with open(raw, 'rb') as f:
                    for c in C:
                        x, y = sp(c[0]), sp(c[1])
                        f.seek(round((c[2] - t0) * R) * 2)
                        z = f.read((y - x) * 2)
                        buf[x * 2:x * 2 + len(z)] = z
            ch.append(buf)
        pcm = os.path.join(tmp, 'mix.raw')
        with open(pcm, 'wb') as f:
            if len(ch) == 1:
                f.write(ch[0])
            else:
                L, Q = array('H'), array('H')
                L.frombytes(bytes(ch[0])); Q.frombytes(bytes(ch[1]))
                m = array('H', bytes(N * 4)); m[0::2] = L; m[1::2] = Q
                m.tofile(f)
        os.makedirs(os.path.dirname(os.path.abspath(a.o)), exist_ok=True)
        ff(['-f', 's16le', '-ar', str(R), '-ac', str(len(ch)), '-i', pcm] + (['-c:a', 'libmp3lame', '-b:a', '192k'] if a.o.endswith('.mp3') else []) + [a.o])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out({'ok': True, 'file': os.path.abspath(a.o), 'seconds': round(N / R, 2), 'channels': len(T),
         'left': list(T[0]['files']), 'right': list(T[1]['files']) if len(T) > 1 else None})


# ------------------------------------------------------------------- SRT
def read_srt(p):
    s = open(p, encoding='utf-8-sig').read().replace('\r', '')
    f = lambda t: sum(float(x) * m for x, m in zip(t.strip().replace(',', '.').split(':'), (3600, 60, 1)))
    C = []
    for b in re.split(r'\n\s*\n', s.strip()):
        l = b.split('\n')
        i = next((k for k, x in enumerate(l) if '-->' in x), None)
        if i is not None:
            a, z = l[i].split('-->')
            C.append((f(a), f(z.split()[0]), ' '.join(x.strip() for x in l[i + 1:])))
    return C


def cmd_cues(a):
    C = read_srt(a.srt)
    lo, hi = getattr(a, 'from'), a.to
    S = [c for c in C if (lo is None or c[1] > lo) and (hi is None or c[0] < hi) and (not a.find or a.find in c[2].replace(' ', ''))]
    lv = None
    if a.audio:
        if len(S) > 400:
            fail('too_long', '話者の見分けは400枚までです', '--from と --to で範囲を絞る')
        t0, t1 = S[0][0], S[-1][1]
        r = run(['ffmpeg', '-v', 'error', '-ss', str(t0), '-t', str(t1 - t0), '-i', a.audio, '-ac', '2', '-ar', '8000', '-f', 's16le', '-'])
        x = array('h'); x.frombytes(r.stdout[:len(r.stdout) // 4 * 4])

        def lv(b, e):
            z = x[int((b - t0) * 8000) * 2:int((e - t0) * 8000) * 2]
            l, q = (math.sqrt(sum(v * v for v in z[k::2]) / max(1, len(z) // 2)) for k in (0, 1))
            return 'L' if l > q else 'R'
    for b, e, t in S:
        print('%8.2f %8.2f %s%s' % (b, e, (lv(b, e) + ' ') if lv else '', t))
    print('（全%d枚のうち%d枚。最後の字幕は %.1f 秒で終わる）' % (len(C), len(S), C[-1][1] if C else 0), file=sys.stderr)


# ----------------------------------------------------------- ワイプと描画エリア
def grab(path, t, crop, size, dst):
    r = run(['ffmpeg', '-v', 'error', '-y', '-ss', '%.3f' % t, '-i', path, '-frames:v', '1', '-vf', 'crop=%d:%d:%d:%d,scale=%d:%d' % (crop[2], crop[3], crop[0], crop[1], size[0], size[1]), '-q:v', '2', dst])
    return r.returncode == 0 and os.path.exists(dst)


class Wipes:
    def __init__(self, P, n=0):
        self.P, self.w, self.pr = P, (P['wipes'][n] if len(P['wipes']) > n else None), None
        if P['prproj'] and self.w and self.w['intervals']:
            self.pr = Project(P['prproj'])
            self.seq = max(self.pr.seqs(P['sequence']['name']), key=lambda x: len(self.pr.items(x)))
            self.items = self.pr.items(self.seq)
            self.src = next(i for i in self.items if [x['rect'] for x in self.pr.leaves(i, P['sequence']['frame'])] == self.w['rects'])

    def at(self, t, folder, tag):
        """時刻 t のワイプ画像。その時刻にワイプが無くても、同じマルチカムの別の画角から作る"""
        if not self.w:
            return []
        L = []
        if self.pr:
            for i in self.items:
                if not i['start'] <= t < i['end']:
                    continue
                if self.src['multicam'] and i['multicam'] and i['nest'] is self.src['nest']:
                    L = self.pr.leaves(dict(i, angle=self.src['angle']), self.P['sequence']['frame'], t0=t)
                elif i['path'] == self.src['path'] and not self.src['multicam']:
                    L = self.pr.leaves(i, self.P['sequence']['frame'], t0=t)
                if L and [x['rect'] for x in L] == self.w['rects']:
                    break
                L = []
        R = []
        for n, r in enumerate(self.w['rects']):
            d = {'rect': r}
            if L:
                f, p = '%s_%d.jpg' % (tag, n + 1), remap(L[n]['path'])
                if os.path.exists(p) and grab(p, L[n]['time'], L[n]['crop'], (r[2] - r[0], r[3] - r[1]), os.path.join(folder, f)):
                    d['file'] = f
            R.append(d)
        return R


def roots_for(p):
    d = os.path.dirname(os.path.abspath(p))
    for _ in range(5):
        ROOTS.append(d)
        d = os.path.dirname(d)


def largest_free(W, H, avoid, m, top, outer):
    """避ける矩形に触れない、いちばん大きい長方形"""
    B = [(r[0] - m, r[1] - m, r[2] + m, r[3] + m) for r in avoid]
    X = sorted({outer, W - outer} | {v for b in B for v in (b[0], b[2]) if outer < v < W - outer})
    Y = sorted({top, H - top} | {v for b in B for v in (b[1], b[3]) if top < v < H - top})
    best = None
    for i, x0 in enumerate(X):
        for x1 in X[i + 1:]:
            for j, y0 in enumerate(Y):
                for y1 in Y[j + 1:]:
                    if any(b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0 for b in B):
                        continue
                    # 細長い帯より、図が描ける形を選ぶ
                    w, h = x1 - x0, y1 - y0
                    s = w * h * min(1, 2.2 * h / w, 2.2 * w / h)
                    if best is None or s > best[0]:
                        best = (s, [round(x0), round(y0), round(x1), round(y1)])
    return best[1] if best else [outer, top, W - outer, H - top]


def red_frame(img, pic, W, H):
    """スクショに描かれた赤枠の内側を、シーケンスの座標で返す"""
    w = 960
    h = round(w * pic[3] / pic[2])
    r = run(['ffmpeg', '-v', 'error', '-i', img, '-vf', 'crop=%d:%d:%d:%d,scale=%d:%d,format=rgb24' % (pic[2], pic[3], pic[0], pic[1], w, h), '-frames:v', '1', '-f', 'rawvideo', '-'])
    b = r.stdout
    if len(b) < w * h * 3:
        fail('bad_picture', '--picture の範囲を切り出せませんでした', 'スクショの中で映像が映っている範囲を、画素で x,y,幅,高さ の順に渡す')
    red = [[b[(y * w + x) * 3] > 170 and b[(y * w + x) * 3 + 1] < 85 and b[(y * w + x) * 3 + 2] < 95 for x in range(w)] for y in range(h)]

    def runs(line, gap=6):
        best = cur = hole = 0
        for v in line:
            if v:
                cur += 1 + hole; hole = 0
            elif cur and hole < gap:
                hole += 1
            else:
                cur = hole = 0
            best = max(best, cur)
        return best
    X = [x for x in range(w) if runs([red[y][x] for y in range(h)]) > h * 0.2]
    Y = [y for y in range(h) if runs(red[y]) > w * 0.2]
    if len(X) < 2 or len(Y) < 2 or X[-1] - X[0] < w * 0.15 or Y[-1] - Y[0] < h * 0.15:
        return None

    def inner(V):
        i, j = 0, len(V) - 1
        while i + 1 < len(V) and V[i + 1] - V[i] <= 2 and V[i + 1] - V[0] < 14:
            i += 1
        while j > 0 and V[j] - V[j - 1] <= 2 and V[-1] - V[j - 1] < 14:
            j -= 1
        return V[i] + 1, V[j]
    x0, x1 = inner(X); y0, y1 = inner(Y)
    return [round(x0 * W / w), round(y0 * H / h), round(x1 * W / w), round(y1 * H / h)]


def cmd_area(a):
    P = load(a.project)
    roots_for(P['xml'])
    W, H = P['sequence']['frame']
    k = min(W, H) / 1080
    os.makedirs(a.o, exist_ok=True)
    avoid, imgs, how = [], [], 'ワイプと字幕の位置から'
    w = P['wipes'][a.wipe] if len(P['wipes']) > a.wipe else None
    t = a.at if a.at is not None else (w['intervals'][0][0] + 1 if w and w['intervals'] else 0)
    for g in P['graphics']:
        if g['path'] and g['start'] <= t < g['end'] and os.path.exists(g['path']) and g['path'].lower().endswith(IMG[:3]):
            f = '背景.jpg'
            ff(['-i', g['path'], '-frames:v', '1', '-vf', 'scale=%d:%d' % (W, H), '-q:v', '2', os.path.join(a.o, f)])
            imgs.append({'file': f, 'rect': [0, 0, W, H]})
            break
    if w:
        for d in Wipes(P, a.wipe).at(t, a.o, 'wipe'):
            avoid.append({'rect': d['rect'], 'label': 'ワイプ'})
            if 'file' in d:
                imgs.append(d)
    if a.caption_lines:
        top = a.caption_top or round(H * (0.875 if a.caption_lines == 2 else 0.915))
        avoid.append({'rect': [round(W * 0.05), top, round(W * 0.95), round(H * 0.986)], 'label': '字幕'})
    for r in a.avoid or []:
        avoid.append({'rect': [int(x) for x in r.split(',')], 'label': '指定の範囲'})
    if a.screenshot:
        if not a.picture:
            fail('need_picture', 'スクショの中の映像の範囲が必要です', '画像を見て、--picture x,y,幅,高さ を画素で渡す（モニターの枠やボタンは含めない）')
        pic = [int(x) for x in a.picture.split(',')]
        area = red_frame(a.screenshot, pic, W, H)
        ff(['-i', a.screenshot, '-frames:v', '1', '-vf', 'crop=%d:%d:%d:%d,scale=%d:%d' % (pic[2], pic[3], pic[0], pic[1], W, H), '-q:v', '2', os.path.join(a.o, 'スクショ.jpg')])
        imgs = [{'file': 'スクショ.jpg', 'rect': [0, 0, W, H]}]
        how = 'スクショの赤枠から'
        if area is None and not a.rect:
            save(os.path.join(a.o, 'area.json'), {'frame': [W, H], 'images': imgs, 'avoid': avoid, 'area': [0, 0, W, H]})
            out({'ok': True, 'area': None, 'message': '赤枠は見つかりませんでした', 'image': os.path.join(a.o, 'スクショ.jpg'),
                 'next_steps': ['スクショ.jpg はシーケンスと同じ大きさにそろえてある。目で見てワイプ・字幕・ロゴの位置を読み、--rect で案を渡してやり直す']})
    if a.rect:
        area, how = [int(x) for x in a.rect.split(',')], '指定から'
    elif not a.screenshot:
        area = largest_free(W, H, [x['rect'] for x in avoid if x['label'] != '字幕'] + [[0, x['rect'][1] + round(24 * k), W, H] for x in avoid if x['label'] == '字幕'], round(36 * k), round(40 * k), round(60 * k))
    hit = [x['label'] for x in avoid if x['rect'][0] < area[2] and x['rect'][2] > area[0] and x['rect'][1] < area[3] and x['rect'][3] > area[1]]
    save(os.path.join(a.o, 'area.json'), {'frame': [W, H], 'images': imgs, 'avoid': avoid, 'area': area})
    out({'ok': True, 'area': area, 'size': [area[2] - area[0], area[3] - area[1]], 'how': how, 'wipes': [x['rect'] for x in avoid if x['label'] == 'ワイプ'], 'at': t,
         'warnings': ['描画エリアが %s に重なっています' % '・'.join(sorted(set(hit)))] if hit else [],
         'next_steps': ['node render.mjs area "%s" --out 描画エリア案.png で画像にし、ユーザーに見せて確かめる' % os.path.join(a.o, 'area.json')]})


def cmd_stills(a):
    P, plan = load(a.project), load(a.plan)
    roots_for(P['xml'])
    os.makedirs(a.o, exist_ok=True)
    W, R, n = Wipes(P, a.wipe), {}, 0
    for f in plan['figures']:
        R[f['id']] = W.at((f['start'] + f['end']) / 2, a.o, 'w%s' % f['id'])
        n += sum('file' in x for x in R[f['id']])
    save(os.path.join(a.o, 'stills.json'), R)
    out({'ok': True, 'file': os.path.join(a.o, 'stills.json'), 'images': n, 'note': '' if n else '実際の映像は取り出せなかった。ドラフトではワイプの場所を枠で示す'})


# --------------------------------------------------------------- 候補ページ
def cmd_page(a):
    plan, e = load(a.plan), html.escape
    F = plan['figures']
    tmp = tempfile.mkdtemp(prefix='zukai-')
    cards = []
    for f in F:
        png = os.path.join(a.drafts, 'd%s.png' % f['id'])
        if not os.path.exists(png):
            fail('no_draft', 'ドラフトがありません: ' + png, '先に node render.mjs draft を実行する')
        j = os.path.join(tmp, 'x.jpg')
        ff(['-i', png, '-vf', 'scale=1440:-2', '-q:v', '3', j])
        img = base64.b64encode(open(j, 'rb').read()).decode()
        title = next((i['text'] for i in f['items'] if i['k'] == 'title'), f.get('slug', ''))
        row = ''.join('<dt>%s</dt><dd>%s</dd>' % (n, e(v)) for n, v in (('元の発言', '「%s」' % f['quote'] if f.get('quote') else ''), ('図にする理由', f.get('why')), ('確認', f.get('note'))) if v)
        cards.append('<article data-n="%s" data-t="%s"><header><b class="no">%s</b><span class="tm">%s〜%s</span><span>%s</span>%s</header><h2>%s</h2><img src="data:image/jpeg;base64,%s" alt="候補%sのドラフト：%s"><dl>%s</dl>'
                     '<div class="v" role="group" aria-label="候補%sの判定"><button>採用</button><button>直す</button><button>不採用</button></div><label>理由や直し方<input type="text" placeholder="例：矢印を逆に、時間を短く"></label></article>'
                     % (e(f['id']), e(title), e(f['id'].lstrip('0') or f['id']), clock(f['start']), clock(f['end']), e(f.get('type', '')), '<span class="r">おすすめ</span>' if f.get('pick') else '', e(title), img, e(f['id']), e(title), row, e(f['id'])))
    shutil.rmtree(tmp, ignore_errors=True)
    skip = ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % tuple(e(str(x.get(k, ''))) for k in ('time', 'what', 'why')) for x in plan.get('skipped', []))
    T = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '../assets/review.html'), encoding='utf-8').read()
    for k, v in (('{{TITLE}}', e(plan.get('title', '図解候補'))), ('{{COUNT}}', str(len(F))), ('{{CARDS}}', ''.join(cards)), ('{{SKIPPED}}', '<h2>見送った箇所</h2><div class="w"><table>%s</table></div>' % skip if skip else '')):
        T = T.replace(k, v)
    os.makedirs(os.path.dirname(os.path.abspath(a.o)), exist_ok=True)
    open(a.o, 'w', encoding='utf-8').write(T)
    out({'ok': True, 'file': os.path.abspath(a.o), 'candidates': len(F), 'kb': len(T.encode()) // 1024})


# --------------------------------------------------------------- XML に置く
def adopted(plan, movs, exts=('.mov', '.mkv', '.mp4')):
    R = []
    for f in plan['figures']:
        if f.get('status') != '採用':
            continue
        n = f.get('file') or '図解' + f['id']
        p = next((os.path.join(movs, n + x) for x in exts if os.path.exists(os.path.join(movs, n + x))), None)
        if not p:
            fail('no_movie', '動画がありません: %s' % n, '先に node render.mjs film を実行する')
        R.append((f, p))
    if not R:
        fail('no_adopted', '採用になっている図解がありません', 'plan.json の status に「採用」と書く')
    return R


def quote_url(p):
    """Premiere が書く pathurl と同じ形（16進は小文字）"""
    return 'file://localhost' + re.sub(r'%[0-9A-F]{2}', lambda m: m.group(0).lower(), up.quote(p, safe='/'))


def cmd_place(a):
    P, plan = load(a.project), load(a.plan)
    if os.path.abspath(a.o) == P['xml'] or os.path.exists(a.o) and os.path.samefile(a.o, P['xml']):
        fail('would_overwrite', '元の XML は上書きしません', '別の名前を -o に渡す')
    q = P['sequence']
    n, d = (int(x) for x in q['fps'].split('/'))
    fr = lambda t: round(t * n / d)
    M = [(f, p, fr(f['start']), fr(f['end'])) for f, p in adopted(plan, a.movs, ('.mov', '.mp4'))]
    M.sort(key=lambda m: m[2])
    for x, y in zip(M, M[1:]):
        if x[3] > y[2]:
            fail('overlap', '図解 %s と %s の時間が重なっています' % (x[0]['id'], y[0]['id']), 'plan.json の start / end を直す')
    for f, p, s, e in M:
        r = run(['ffprobe', '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', p]).stdout.decode().strip().strip(',')
        if r.isdigit() and int(r) != e - s:
            fail('stale_movie', '図解 %s の動画は %s フレームで、plan.json の %d フレームと違います' % (f['id'], r, e - s), 'plan.json を直した後に film をやり直していない。描き直す')
    busy = lambda t, cam=False: any(o[0] < e and o[1] > s and (o[2] or not cam) for o in P['occupied'].get(str(t), []) for _, _, s, e in M)
    raw = open(P['xml'], 'rb').read()
    root = ET.fromstring(raw)
    seq = next(s for s in sequences(root) if s.get('id') == q['id'])
    V = seq.find('media/video')
    tracks = V.findall('track')
    # カメラの映像より上で、空いているいちばん下のトラックに置く。ロゴなど、ずっと載っている図版の下に入る
    low = max([t for t in range(1, len(tracks) + 1) if busy(t, True)] or [0]) + 1
    tr = a.track or next(t for t in range(low, low + 50) if not busy(t))
    if busy(tr):
        fail('track_busy', 'V%d は図解の時刻に使われています' % tr, '--track で空いているトラックを選ぶ')
    while len(V.findall('track')) < tr:
        t = ET.SubElement(V, 'track')
        ET.SubElement(t, 'enabled').text = 'TRUE'; ET.SubElement(t, 'locked').text = 'FALSE'
    track = V.findall('track')[tr - 1]
    ids = lambda tag, pre: max([int(x.get('id')[len(pre):]) for x in root.iter(tag) if re.fullmatch(pre + r'\d+', x.get('id') or '')] or [0])
    ci, fi = ids('clipitem', 'clipitem-'), ids('file', 'file-')
    W, H = q['frame']
    rt = '<rate><timebase>%d</timebase><ntsc>%s</ntsc></rate>' % (q['timebase'], 'TRUE' if q['ntsc'] else 'FALSE')
    folder = a.media_root or os.path.abspath(a.movs)
    new = []
    for i, (f, p, s, e) in enumerate(M, 1):
        nm, L = html.escape(os.path.basename(p)), e - s
        new.append(ET.fromstring(
            '<clipitem id="clipitem-%d"><name>%s</name><enabled>TRUE</enabled><duration>%d</duration>%s<start>%d</start><end>%d</end><in>0</in><out>%d</out>'
            '<pproTicksIn>0</pproTicksIn><pproTicksOut>%d</pproTicksOut><alphatype>none</alphatype><pixelaspectratio>square</pixelaspectratio><anamorphic>FALSE</anamorphic>'
            '<file id="file-%d"><name>%s</name><pathurl>%s</pathurl>%s<duration>%d</duration><timecode>%s<string>%s</string><frame>0</frame><displayformat>%s</displayformat></timecode>'
            '<media><video><samplecharacteristics>%s<width>%d</width><height>%d</height><anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></video></media></file>'
            '<labels><label2>Mango</label2></labels></clipitem>'
            % (ci + i, nm, L, rt, s, e, L, L * TICKS * d // n, fi + i, nm, html.escape(quote_url(folder.rstrip('/') + '/' + os.path.basename(p))), rt, L, rt,
               '00;00;00;00' if q['ntsc'] and q['df'] else '00:00:00:00', 'DF' if q['ntsc'] and q['df'] else 'NDF', rt, W, H)))
    kids = list(track)
    pos = max([k for k, c in enumerate(kids) if c.tag in ('clipitem', 'generatoritem', 'transitionitem')] or [-1]) + 1
    after = [k for k, c in enumerate(kids) if c.tag == 'clipitem' and int(c.findtext('start') or 0) >= M[0][2]]
    if after:  # 時刻の順に並べる
        allc = sorted([c for c in kids if c.tag == 'clipitem'] + new, key=lambda c: int(c.findtext('start')) if int(c.findtext('start')) >= 0 else int(c.findtext('end')))
        pos = min(k for k, c in enumerate(kids) if c.tag == 'clipitem')
        for c in kids:
            if c.tag == 'clipitem':
                track.remove(c)
        for k, c in enumerate(allc):
            track.insert(pos + k, c)
    else:
        for k, c in enumerate(new):
            track.insert(pos + k, c)
    title = a.name or q['name'] + '_図解追加'
    seq.find('name').text = title
    if seq.find('uuid') is not None:
        seq.find('uuid').text = str(uuid.uuid4())
    # 使っていない別のシーケンスは省く。読み込んだときに同じ名前のものが増えるのを防ぐ
    box, dropped = root.find('project/children'), []
    for s in (list(box) * 3 if box is not None else []):  # 入れ子の外側から順に外れるので、3巡する
        if s.tag != 'sequence' or s is seq or s not in list(box):
            continue
        inner = {x.get('id') for x in s.iter() if x.tag in ('file', 'sequence') and len(x)}
        used = {x.get('id') for c in box if c is not s for x in c.iter() if x.tag in ('file', 'sequence')}
        have = {x.get('id') for c in box if c is not s for x in c.iter() if x.tag in ('file', 'sequence') and len(x)}
        if not (inner & used) - have:
            dropped.append(s.findtext('name')); box.remove(s)
    body = ET.tostring(root, encoding='unicode')
    os.makedirs(os.path.dirname(os.path.abspath(a.o)), exist_ok=True)
    with open(a.o, 'w', encoding='utf-8-sig' if raw[:3] == b'\xef\xbb\xbf' else 'utf-8', newline='\n') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + '\n')
    # 書いた内容を読み直して確かめる
    z, seen, bad = ET.fromstring(body), set(), []
    for x in z.iter('file'):
        if len(x):
            seen.add(x.get('id'))
        elif x.get('id') not in seen:
            bad.append('定義より先に参照されている: ' + str(x.get('id')))
    cid = [c.get('id') for c in z.iter('clipitem') if c.get('id')]
    if len(cid) != len(set(cid)):
        bad.append('クリップの番号が重複')
    skipped = bool(P['prproj']) and sum(len(v) for v in P['occupied'].values()) > sum(len(t.findall('clipitem')) for t in seq.findall('media/video/track')) - len(new)
    out({'ok': not bad, 'file': os.path.abspath(a.o), 'sequence': title, 'track': 'V%d' % tr, 'problems': bad, 'dropped_sequences': dropped,
         'clips': [{'id': f['id'], 'file': os.path.basename(p), 'in': timecode(s, q['timebase'], q['ntsc'], q['df']), 'out': timecode(e, q['timebase'], q['ntsc'], q['df'])} for f, p, s, e in M],
         'xml_lost_clips': skipped,
         'next_steps': ['XML はマルチカムなどを運べない。読み込んだシーケンスから図解のクリップだけをコピーし、元のシーケンスの V%d に貼ってもらう' % tr] if skipped else ['読み込んだシーケンスで表示を確かめてもらう']})


def cmd_verify(a):
    """貼り付けた後の prproj を読み、図解が予定の時刻にあるかを照合する"""
    P, plan = load(a.project), load(a.plan)
    if not P['prproj']:
        fail('no_prproj', 'prproj の場所が分かりません', 'inspect に --prproj を渡してやり直す')
    q = P['sequence']
    n, d = (int(x) for x in q['fps'].split('/'))
    R, off = [], 0
    for f in plan['figures']:
        if f.get('status') != '採用':
            continue
        nm = f.get('file') or '図解' + f['id']
        g = [x for x in P['graphics'] if os.path.splitext(x['name'])[0] == nm]
        want = round(f['start'] * n / d)
        if not g:
            R.append({'id': f['id'], 'placed': False}); off += 1
            continue
        have = min((round(x['start'] * n / d) for x in g), key=lambda v: abs(v - want))
        off += abs(have - want) > a.tolerance
        R.append({'id': f['id'], 'placed': True, 'track': g[0]['track'], 'planned': timecode(want, q['timebase'], q['ntsc'], q['df']), 'actual': timecode(have, q['timebase'], q['ntsc'], q['df']), 'frames_off': have - want})
    s = {r['frames_off'] for r in R if r['placed']}
    out({'ok': True, 'match': not off, 'figures': R, 'next_steps': [] if not off else [
        '全部が同じだけずれている。まとめて %+d フレーム動かせば合う' % -min(s) if len(s) == 1 and all(r['placed'] for r in R) else 'ずれている図解を planned の時刻に動かす',
        'わざと動かしたのかもしれないので、直すかどうかはユーザーに聞く']})


def cmd_preview(a):
    plan = load(a.plan)
    n, d = (int(x) for x in str(plan['fps']).split('/'))
    M, I, G, C = adopted(plan, a.movs), [], '', ''
    for k, (f, p) in enumerate(M):
        s = round(f['start'] * n / d); L = (round(f['end'] * n / d) - s) * d / n
        I += ['-i', p, '-ss', '%.6f' % (s * d / n), '-t', '%.6f' % L, '-i', a.audio]
        G += '[%d:v]scale=%s,format=yuv420p,setsar=1[v%d];[%d:a]aformat=channel_layouts=mono,apad,atrim=0:%.6f,asetpts=N/SR/TB[a%d];' % (2 * k, '1280:-2' if plan['frame'][0] >= plan['frame'][1] else '-2:1280', k, 2 * k + 1, L, k)
        C += '[v%d][a%d]' % (k, k)
    ff(I + ['-filter_complex', G + C + 'concat=n=%d:v=1:a=1[v][a]' % len(M), '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-crf', '20', '-preset', 'veryfast',
            '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', a.o])
    out({'ok': True, 'file': os.path.abspath(a.o), 'mb': round(os.path.getsize(a.o) / 1048576, 1), 'count': len(M)})


def cmd_prores(a):
    R = []
    for f in sorted(os.listdir(a.dir)):
        if f.endswith('.mkv') and not f.startswith('._'):
            o = os.path.join(a.dir, f[:-4] + '.mov')
            ff(['-i', os.path.join(a.dir, f), '-c:v', 'prores_ks', '-profile:v', '2', '-vendor', 'apl0', '-pix_fmt', 'yuv422p10le', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv', '-video_track_timescale', '30000', '-movflags', '+write_colr', o])
            R.append(o)
    out({'ok': bool(R), 'files': R, 'message': '' if R else 'mkv がありません'})


def cmd_doctor(a):
    r = {'ok': True, 'python': sys.version.split()[0], 'next_steps': []}
    for t in ('ffmpeg', 'ffprobe', 'node'):
        r[t] = shutil.which(t)
        if not r[t]:
            r['ok'] = False
            r['next_steps'].append('%s を入れる（brew install %s）' % (t, 'ffmpeg' if t != 'node' else 'node'))
    if r['node']:
        q = run([r['node'], os.path.join(os.path.dirname(os.path.abspath(__file__)), 'render.mjs'), 'doctor']).stdout.decode()
        try:
            z = json.loads(q[:q.rindex('}') + 1])
            r['render'] = {k: z.get(k) for k in ('node', 'chrome', 'font')}
            r['ok'] = r['ok'] and z['ok']
            r['next_steps'] += [x for x in z['next_steps'] if x not in r['next_steps']]
        except ValueError:
            r['ok'] = False
            r['next_steps'].append('Node 22 以降を入れる（今の node では描画の部品が動かない）')
    out(r)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='cmd', required=True)
    c = s.add_parser('doctor')
    c = s.add_parser('inspect'); c.add_argument('xml'); c.add_argument('--prproj'); c.add_argument('--sequence'); c.add_argument('--root', action='append'); c.add_argument('-o', default='project.json')
    c = s.add_parser('audio'); c.add_argument('project'); c.add_argument('--tracks'); c.add_argument('-o', required=True)
    c = s.add_parser('cues'); c.add_argument('srt'); c.add_argument('--from', type=float); c.add_argument('--to', type=float); c.add_argument('--find'); c.add_argument('--audio')
    c = s.add_parser('area'); c.add_argument('project'); c.add_argument('-o', required=True); c.add_argument('--at', type=float); c.add_argument('--rect'); c.add_argument('--wipe', type=int, default=0)
    c.add_argument('--caption-lines', type=int, default=2, choices=(0, 1, 2)); c.add_argument('--caption-top', type=int); c.add_argument('--avoid', action='append'); c.add_argument('--screenshot'); c.add_argument('--picture')
    c = s.add_parser('stills'); c.add_argument('project'); c.add_argument('plan'); c.add_argument('-o', required=True); c.add_argument('--wipe', type=int, default=0)
    c = s.add_parser('page'); c.add_argument('plan'); c.add_argument('--drafts', required=True); c.add_argument('-o', required=True)
    c = s.add_parser('place'); c.add_argument('project'); c.add_argument('plan'); c.add_argument('--movs', required=True); c.add_argument('-o', required=True); c.add_argument('--track', type=int); c.add_argument('--name'); c.add_argument('--media-root')
    c = s.add_parser('preview'); c.add_argument('plan'); c.add_argument('--movs', required=True); c.add_argument('--audio', required=True); c.add_argument('-o', required=True)
    c = s.add_parser('verify'); c.add_argument('project'); c.add_argument('plan'); c.add_argument('--tolerance', type=int, default=2)
    c = s.add_parser('prores'); c.add_argument('dir')
    a = p.parse_args()
    for k in ('xml', 'project', 'plan', 'srt', 'audio', 'screenshot'):
        v = getattr(a, k, None)
        if isinstance(v, str) and not visible(v):
            fail('not_found', 'ファイルがありません: ' + v, 'パスを確かめる')
    globals()['cmd_' + a.cmd](a)


if __name__ == '__main__':
    main()
