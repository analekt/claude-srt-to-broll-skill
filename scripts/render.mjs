#!/usr/bin/env node
// 図解を Chrome で描き、静止画・動画にする。追加パッケージは不要（Node 22 以降と Chrome、ffmpeg だけ）。
//   node render.mjs doctor
//   node render.mjs draft plan.json --out DIR [--ids 04,05] [--stills stills.json]
//   node render.mjs at    plan.json --out DIR --id 04 --times 1,3.5,8
//   node render.mjs film  plan.json --out DIR [--ids 04,05] [--codec prores|lossless] [--jobs 2]
//   node render.mjs area  area.json --out FILE.png
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENGINE = fs.readFileSync(path.join(HERE, '../assets/engine.js'), 'utf8');
const [cmd, file, ...rest] = process.argv.slice(2);
const opt = {}; const argv = file && file.startsWith('--') ? [file, ...rest] : rest;
for (let i = 0; i < argv.length; i++) if (argv[i].startsWith('--')) opt[argv[i].slice(2)] = argv[i + 1]?.startsWith('--') || argv[i + 1] === undefined ? true : argv[++i];
const done = (o) => { console.log(JSON.stringify(o, null, 1)); process.exit(o.ok === false ? 1 : 0); };
const fail = (error, message, hint) => done({ ok: false, error, message, hint });

export function findChrome() {
  const h = os.homedir(), c = [process.env.ZUKAI_CHROME,
    ...['Google Chrome', 'Google Chrome Canary', 'Chromium', 'Microsoft Edge', 'Brave Browser'].flatMap((n) => [`/Applications/${n}.app/Contents/MacOS/${n}`, `${h}/Applications/${n}.app/Contents/MacOS/${n}`]),
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'];
  for (const base of [`${h}/Library/Caches/ms-playwright`, `${h}/.cache/ms-playwright`, `${h}/.cache/puppeteer`, `${h}/.cache/hyperframes`]) {
    try {
      for (const e of fs.readdirSync(base, { recursive: true })) if (/(MacOS\/(Google Chrome for Testing|Chromium)|chrome-linux(64)?\/chrome|chrome-headless-shell)$/.test(e)) c.push(path.join(base, e));
    } catch { /* 無ければ次へ */ }
  }
  return c.find((p) => p && fs.existsSync(p) && fs.statSync(p).isFile());
}

async function launch() {
  if (typeof WebSocket === 'undefined') fail('old_node', `Node ${process.version} では動きません`, 'Node 22 以降を入れる（brew install node、または nvm install 22）');
  const bin = findChrome();
  if (!bin) fail('no_chrome', 'Chrome が見つかりません', 'Google Chrome を入れるか、環境変数 ZUKAI_CHROME に実行ファイルの場所を入れる');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'zukai-'));
  const args = ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${dir}`, '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--force-device-scale-factor=1', '--force-color-profile=srgb', '--allow-file-access-from-files', '--disable-extensions', '--mute-audio', '--disable-component-update', '--disable-background-networking', '--disable-sync'];
  if (process.getuid?.() === 0) args.push('--no-sandbox');
  const proc = spawn(bin, [...args, 'about:blank'], { stdio: 'ignore' });
  const portFile = path.join(dir, 'DevToolsActivePort');
  for (let i = 0; i < 200 && !(fs.existsSync(portFile) && fs.readFileSync(portFile, 'utf8').includes('\n')); i++) await new Promise((r) => setTimeout(r, 50));
  if (!fs.existsSync(portFile)) { proc.kill(); fail('chrome_failed', 'Chrome を起動できませんでした', `次を直接試す: "${bin}" --version`); }
  const [port, wsPath] = fs.readFileSync(portFile, 'utf8').trim().split('\n');
  const ws = new WebSocket(`ws://127.0.0.1:${port}${wsPath}`);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = () => j(new Error('Chrome に接続できません')); });
  let id = 0; const wait = new Map();
  ws.onmessage = (m) => { const d = JSON.parse(m.data), w = wait.get(d.id); if (w) { wait.delete(d.id); d.error ? w[1](new Error(d.error.message)) : w[0](d.result); } };
  const send = (method, params = {}, sessionId) => new Promise((r, j) => { wait.set(++id, [r, j]); ws.send(JSON.stringify({ id, method, params, sessionId })); });
  return {
    async page(w, h) {
      const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
      const { sessionId: s } = await send('Target.attachToTarget', { targetId, flatten: true });
      await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false }, s);
      const ev = async (expression) => {
        const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, s);
        if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
        return r.result.value;
      };
      return {
        ev,
        async html(body) {
          const f = path.join(dir, `p${++id}.html`);
          fs.writeFileSync(f, `<!DOCTYPE html><meta charset="utf-8"><body style="margin:0;background:#000">${body}</body>`);
          await send('Page.enable', {}, s); await send('Page.navigate', { url: pathToFileURL(f).href }, s);
          for (let i = 0; i < 200; i++) { if (await ev('document.readyState==="complete"&&location.protocol==="file:"').catch(() => false)) break; await new Promise((r) => setTimeout(r, 25)); }
          await ev('Promise.all([document.fonts.ready,...[...document.images].map(i=>i.decode().catch(()=>0))]).then(()=>1)');
        },
        shot: async () => Buffer.from((await send('Page.captureScreenshot', { format: 'png', optimizeForSpeed: true }, s)).data, 'base64'),
        close: () => send('Target.closeTarget', { targetId }),
      };
    },
    close() {
      return new Promise((r) => { proc.once('exit', r); send('Browser.close').catch(() => proc.kill()); setTimeout(() => { proc.kill('SIGKILL'); r(); }, 3000).unref(); })
        .then(() => { try { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 }); } catch { /* 一時フォルダ */ } });
    },
  };
}
const dataUrl = (f) => `data:image/${/png$/i.test(f) ? 'png' : 'jpeg'};base64,${fs.readFileSync(f).toString('base64')}`;
const js = (o) => JSON.stringify(o).replace(/</g, '\\u003c');
const name = (f) => f.file || `図解${f.id}`;

function loadPlan() {
  const plan = JSON.parse(fs.readFileSync(file, 'utf8'));
  for (const k of ['frame', 'fps', 'area', 'figures']) if (!plan[k]) fail('bad_plan', `plan.json に ${k} がありません`, 'references/figures.md の書式を見る');
  return plan;
}
const pick = (plan) => { const ids = (opt.ids || opt.id) && String(opt.ids || opt.id).split(','); return ids ? ids.map((i) => plan.figures.find((f) => String(f.id) === i) || fail('no_figure', `図解 ${i} が plan.json にありません`)) : plan.figures; };
async function mount(pg, plan, fig, wipes) {
  await pg.html(`<div id="s"></div><script>${ENGINE}</script>`);
  await pg.ev(`window.z=Zukai.mount(document.getElementById('s'),${js({ ...plan, figures: undefined })},${js(fig)},${js({ wipes })});z.draft();Promise.all([...document.querySelectorAll('image')].map(i=>new Promise(r=>{const m=new Image();m.onload=m.onerror=r;m.src=i.getAttribute('href')}))).then(()=>1)`);
}
async function sheet(br, files, out, cols = 2, w = 960) {
  const [fw, fh] = opt._frame, h = Math.round(w * fh / fw), rows = Math.ceil(files.length / cols), pg = await br.page(w * cols, h * rows);
  await pg.html(`<div style="display:grid;grid-template-columns:repeat(${cols},${w}px)">${files.map((f) => `<img src="${dataUrl(f)}" style="width:${w}px;height:${h}px;box-sizing:border-box;border:1px solid #333">`).join('')}</div>`);
  fs.writeFileSync(out, await pg.shot()); await pg.close();
}

async function draft() {
  const plan = loadPlan(), out = opt.out || 'drafts', st = opt.stills ? JSON.parse(fs.readFileSync(opt.stills, 'utf8')) : {};
  opt._frame = plan.frame; fs.mkdirSync(out, { recursive: true });
  const br = await launch(), pg = await br.page(...plan.frame), res = [], files = [];
  for (const f of pick(plan)) {
    const still = st[f.id], base = opt.stills ? path.dirname(path.resolve(opt.stills)) : '';
    const wipes = (still || plan.wipes || []).map((w) => ({ rect: w.rect || w, src: w.file ? dataUrl(path.resolve(base, w.file)) : undefined }));
    await mount(pg, plan, f, wipes);
    const p = path.join(out, `d${f.id}.png`); fs.writeFileSync(p, await pg.shot()); files.push(p);
    res.push({ id: f.id, file: p, issues: await pg.ev('z.check(true)'), timing: await pg.ev('z.lint()') });
  }
  const sheets = [];
  for (let i = 0; i < files.length; i += 6) { const s = path.join(out, `sheet${i / 6 + 1}.png`); await sheet(br, files.slice(i, i + 6), s); sheets.push(s); }
  await br.close(); done({ ok: true, clean: res.every((r) => !r.issues.length), drafts: res, sheets });
}
async function at() {
  const plan = loadPlan(), [f] = pick(plan), out = opt.out || 'motion'; opt._frame = plan.frame; fs.mkdirSync(out, { recursive: true });
  const br = await launch(), pg = await br.page(...plan.frame), files = []; await mount(pg, plan, f, (plan.wipes || []).map((rect) => ({ rect })));
  const times = opt.times ? String(opt.times).split(',').map(Number) : [...Array(9)].map((_, i) => +(0.6 + (f.end - f.start - 1) * i / 8).toFixed(2));
  for (const t of times) { await pg.ev(`z.frame(${t})`); const p = path.join(out, `m${f.id}_${t}.png`); fs.writeFileSync(p, await pg.shot()); files.push(p); }
  const s = path.join(out, `motion${f.id}.png`); await sheet(br, files, s, 3, 640); files.forEach((p) => fs.rmSync(p));
  await br.close(); done({ ok: true, sheet: s, times, length: +(f.end - f.start).toFixed(2) });
}
async function film() {
  const plan = loadPlan(), out = opt.out || '図解', figs = opt.ids || opt.id ? pick(plan) : plan.figures.filter((f) => f.status === '採用'), codec = opt.codec || 'prores';
  const no = figs.filter((f) => f.status !== '採用');
  if (no.length || !figs.length) fail('not_adopted', figs.length ? `採用されていない図解です: ${no.map((f) => f.id).join(', ')}` : '採用になっている図解がありません', 'ユーザーの判定を待ち、採用されたものだけ plan.json の status に「採用」と書く');
  fs.mkdirSync(out, { recursive: true });
  const [n, d] = String(plan.fps).split('/').map(Number), fps = n / (d || 1), br = await launch(), res = [], queue = [...figs];
  const v = ['-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv'];
  const enc = codec === 'lossless' ? ['mkv', ['-c:v', 'libx264', '-qp', '0', '-preset', 'veryfast']] : ['mov', ['-c:v', 'prores_ks', '-profile:v', '2', '-vendor', 'apl0', '-movflags', '+write_colr', '-video_track_timescale', String(n)]];
  const work = async () => {
    const pg = await br.page(...plan.frame);
    for (let f; (f = queue.shift());) {
      // 開始・終了を編集のフレームにそろえる。place と同じ丸め方にする
      const s = Math.round(f.start * fps), N = Math.round(f.end * fps) - s, p = path.join(out, `${name(f)}.${enc[0]}`);
      await mount(pg, plan, f, []);
      const ff = spawn('ffmpeg', ['-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'png', '-r', String(plan.fps), '-i', '-', ...v, ...enc[1], p], { stdio: ['pipe', 'ignore', 'pipe'] });
      let err = ''; ff.stderr.on('data', (x) => { err += x; }); const end = new Promise((r) => ff.on('close', r)); ff.stdin.on('error', () => {});
      let last, im, uniq = 0; const bad = new Set();
      for (let i = 0; i < N; i++) {
        const sig = await pg.ev(`z.frame(${i / fps})`);
        if (sig !== last) { im = await pg.shot(); last = sig; uniq++; (await pg.ev('z.check(false)')).forEach((x) => bad.add(x)); }
        if (!ff.stdin.write(im)) await Promise.race([new Promise((r) => ff.stdin.once('drain', r)), end]);
      }
      ff.stdin.end(); const code = await end;
      res.push({ id: f.id, file: p, start_frame: s, frames: N, seconds: +(N / fps).toFixed(2), drawn: uniq, issues: [...bad].slice(0, 5), ...(code ? { error: err.slice(-400) } : {}) });
    }
    await pg.close();
  };
  await Promise.all([...Array(Math.min(+opt.jobs || 2, figs.length))].map(work)); await br.close();
  res.sort((a, b) => figs.findIndex((f) => f.id === a.id) - figs.findIndex((f) => f.id === b.id));
  done({ ok: res.every((r) => !r.error), clean: res.every((r) => !r.issues.length), codec, films: res });
}
async function area() {
  const a = JSON.parse(fs.readFileSync(file, 'utf8')), [W, H] = a.frame, base = path.dirname(path.resolve(file)), br = await launch(), pg = await br.page(W, H), k = Math.min(W, H) / 1080;
  const im = (f, r) => `<img src="${dataUrl(path.resolve(base, f))}" style="position:absolute;left:${r[0]}px;top:${r[1]}px;width:${r[2] - r[0]}px;height:${r[3] - r[1]}px">`;
  const bx = (r, c, t) => `<div style="position:absolute;box-sizing:border-box;left:${r[0]}px;top:${r[1]}px;width:${r[2] - r[0]}px;height:${r[3] - r[1]}px;border:${6 * k}px solid ${c};background:${c}44"><b style="background:${c};color:#fff;font:700 ${28 * k}px/1.6 'Noto Sans CJK JP','Hiragino Sans',sans-serif;padding:0 ${12 * k}px;white-space:nowrap">${t}</b></div>`;
  await pg.html(`<div style="position:relative;width:${W}px;height:${H}px;background:${a.bg || '#10151D'};overflow:hidden">${(a.images || []).map((i) => im(i.file, i.rect)).join('')}${(a.avoid || []).map((i) => bx(i.rect, '#C93A3A', '禁止：' + i.label)).join('')}${bx(a.area, '#1C9A5B', `描画OK　横${a.area[0]}〜${a.area[2]} × 縦${a.area[1]}〜${a.area[3]}`)}</div>`);
  fs.writeFileSync(opt.out || 'area.png', await pg.shot()); await br.close(); done({ ok: true, file: opt.out || 'area.png', area: a.area });
}
async function doctor() {
  const r = { ok: true, node: process.version, chrome: findChrome() || null, next_steps: [] };
  if (+process.versions.node.split('.')[0] < 22) { r.ok = false; r.next_steps.push('Node 22 以降を入れる'); }
  if (!r.chrome) { r.ok = false; r.next_steps.push('Google Chrome を入れる（または ZUKAI_CHROME で場所を指定）'); }
  try { const e = execFileSync('ffmpeg', ['-hide_banner', '-encoders'], { encoding: 'utf8' }); if (!/prores_ks/.test(e)) { r.ok = false; r.next_steps.push('ProRes を書ける ffmpeg を入れる（brew install ffmpeg）'); } } catch { r.ok = false; r.next_steps.push('ffmpeg を入れる（brew install ffmpeg）'); }
  if (r.ok) {
    const br = await launch(), pg = await br.page(400, 200); await pg.html('<p>あ</p>');
    r.font = await pg.ev(`(()=>{const c=document.createElement('canvas').getContext('2d'),w=f=>{c.font='700 40px '+f;return c.measureText('図解がな123').width};const m=w('monospace'),s=w('serif');return ['Noto Sans CJK JP','Noto Sans JP','Hiragino Sans','Hiragino Kaku Gothic ProN'].find(n=>w('"'+n+'",monospace')!==m||w('"'+n+'",serif')!==s)||null})()`);
    if (!r.font) r.next_steps.push('日本語のゴシック体が見つからない。Noto Sans JP を入れるか、plan.json の theme.font で指定する');
    await br.close();
  }
  done(r);
}
const run = { draft, at, film, area, doctor }[cmd];
if (!run) fail('usage', '使い方: node render.mjs doctor|draft|at|film|area ...');
run().catch((e) => fail('render_failed', e.message, 'plan.json の items の書式を references/figures.md で確かめる'));
