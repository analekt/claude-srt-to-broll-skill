/* 図解エンジン
 * plan.json の figure を SVG に組み立て、時刻 t の絵を作る。
 * ブラウザの DOM だけで動き、Node・ffmpeg・Premiere には依存しない。
 *
 *   const z = Zukai.mount(element, plan, figure, { wipes })
 *   z.draft()     完成時の静止画にする
 *   z.frame(t)    図解の開始から t 秒後の絵にする。戻り値は絵の状態を表す文字列（同じなら同じ絵）
 *   z.check(all)  はみ出し・幅超過・文字の重なりを返す
 */
(function (root) {
  'use strict';
  var FONT = '"Noto Sans CJK JP","Noto Sans JP","Hiragino Sans","Hiragino Kaku Gothic ProN",sans-serif';
  var THEME = {
    bg: '#10151D', panel: '#1B2330', text: '#FFFFFF', sub: '#B2B9C3', line: '#7C8798',
    primary: '#254F89', primarySub: '#CFDDF2', bright: '#3074C9', brightSub: '#DCE8F8',
    accent: '#D85926', accentSub: '#F9DDD1', deep: '#A3431D', gray: '#5B6473', broken: '#4A2016',
    font: FONT, titleSize: 56, subSize: 30, footSize: 24
  };
  var ease = function (x) { return 1 - Math.pow(1 - Math.min(1, Math.max(0, x)), 3); };
  var esc = function (s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); };
  var r1 = function (v) { return Math.round(v * 10) / 10; };

  function build(plan, fig, opt) {
    var th = Object.assign({}, THEME, plan.theme || {}, fig.theme || {});
    var W = plan.frame[0], H = plan.frame[1], A = fig.area || plan.area, k = Math.min(W, H) / 1080;
    var cx = (A[0] + A[2]) / 2, nodes = [];
    var col = function (c, d) { c = c || d; return th[c] || c; };
    var rel = function (t, d) { return t === undefined || t === null ? d : t - fig.start; };

    function text(x, y, s, size, o) {
      o = o || {};
      return '<text class="z" x="' + r1(x) + '" y="' + r1(y) + '" font-size="' + size + '" fill="' + col(o.color, 'text') +
        '" text-anchor="' + (o.anchor || 'middle') + '" font-weight="' + (o.weight || 700) + '"' +
        (o.maxw ? ' data-max="' + o.maxw + '"' : '') + '>' + esc(s) + '</text>';
    }
    function rect(i, fill) {
      return '<rect class="z" x="' + i.x + '" y="' + i.y + '" width="' + i.w + '" height="' + i.h + '" rx="' + (i.rx === undefined ? 10 : i.rx) +
        '" fill="' + col(i.fill, fill) + '" stroke="' + (i.stroke ? col(i.stroke) : 'none') + '" stroke-width="' + (i.stroke ? i.sw || 6 : 0) +
        '" stroke-dasharray="' + (i.dash || '') + '"/>';
    }
    /* 箱の中央にそろえた文字。lines = [文字, 大きさ, 色] の並び */
    function boxLines(i) {
      var L = i.lines || [], tot = 0, y, out = [];
      L.forEach(function (l) { tot += (l[1] || 40) * 1.32; });
      y = i.y + i.h / 2 - tot / 2;
      L.forEach(function (l) {
        var s = l[1] || 40;
        out.push(text(i.x + i.w / 2, y + s * 1.02, l[0], s, { color: l[2], maxw: i.w - 28 * k }));
        y += s * 1.32;
      });
      return out;
    }
    function add(svg, i, fx, at, extra) {
      nodes.push(Object.assign({
        svg: svg, fx: i.fx || fx, at: at, d: i.d, out: i.out === undefined ? undefined : i.out - fig.start,
        pulse: (i.pulse || []).map(function (p) { return p - fig.start; })
      }, extra || {}));
    }

    (fig.items || []).forEach(function (i) {
      var at = rel(i.at, i.k === 'foot' ? 0.3 : 0);
      if (i.k === 'title') {
        var y = i.y || A[1] + 64 * k;
        add(text(cx, y, i.text, i.size || th.titleSize * k, { maxw: A[2] - A[0] - 12 }), i, 'fade', at);
        if (i.sub) add(text(cx, y + 54 * k, i.sub, i.subSize || th.subSize * k, { color: 'sub', weight: 500, maxw: A[2] - A[0] - 40 }), i, 'fade', rel(i.subAt, at));
      } else if (i.k === 'foot') {
        add(text(cx, i.y || A[3] - 16 * k, i.text, i.size || th.footSize * k, { color: 'sub', weight: 500, maxw: A[2] - A[0] - 12 }), i, 'fade', at);
      } else if (i.k === 'text') {
        add(text(i.x, i.y, i.text, i.size || 40 * k, { color: i.color, anchor: i.anchor, weight: i.weight, maxw: i.maxw }), i, 'fade', at,
          { c: [i.x, i.y - (i.size || 40 * k) * 0.36] });
      } else if (i.k === 'box') {
        var c = [i.x + i.w / 2, i.y + i.h / 2], amp = Math.min(0.055, 18 * k / i.w), T = boxLines(i);
        if (!i.lineAt) add(rect(i, 'panel') + T.join(''), i, 'rise', at, { c: c, amp: amp });
        else {
          /* 文字を語りに合わせて1行ずつ出す。null は箱と同時 */
          var first = '';
          T.forEach(function (s, n) { if (i.lineAt[n] === null || i.lineAt[n] === undefined) first += s; });
          add(rect(i, 'panel') + first, Object.assign({}, i, { pulse: i.pulse }), 'rise', at, { c: c, amp: amp });
          T.forEach(function (s, n) {
            if (i.lineAt[n] !== null && i.lineAt[n] !== undefined)
              add(s, { fx: 'fade', out: i.out, pulse: i.linePulse && i.linePulse[n] }, 'fade', rel(i.lineAt[n]), { c: c });
          });
        }
      } else if (i.k === 'rect') {
        add(rect(i, 'panel'), i, 'fade', at, {
          c: [i.x + i.w / 2, i.y + i.h / 2], amp: Math.min(0.055, 18 * k / Math.max(i.w, 1)), base: { x: i.x, y: i.y, w: i.w, h: i.h },
          keys: (i.keys || []).map(function (q) { return { t: q[0] - fig.start, v: q[1], d: q[2] || 0.6 }; })
        });
      } else if (i.k === 'bar') {
        add(rect(i, 'bright'), i, 'grow', at, { grow: i.from || 'left', box: [i.x, i.y, i.w, i.h] });
      } else if (i.k === 'dot') {
        add('<circle class="z" cx="' + i.x + '" cy="' + i.y + '" r="' + (i.r || 16 * k) + '" fill="' + col(i.fill, 'text') + '"/>', i, 'fade', at, { c: [i.x, i.y] });
      } else if (i.k === 'arrow' || i.k === 'line') {
        var sw = i.sw || 7 * k, cl = col(i.color, 'line');
        add('<polyline class="z" fill="none" stroke="' + cl + '" stroke-width="' + sw + '"' +
          (i.dots ? ' stroke-dasharray="' + sw / 2 + ' ' + sw * 1.75 + '" stroke-linecap="round"' : '') + '/>' +
          (i.k === 'arrow' ? '<polygon class="z" fill="' + cl + '"/>' : ''), i, 'draw', at, { pts: i.pts, head: i.k === 'arrow' ? 4.2 * sw : 0 });
      } else if (i.k === 'svg') {
        add(i.svg, i, 'fade', at, { c: i.c });
      } else throw new Error('知らない部品です: ' + i.k);
    });

    var wipes = (opt.wipes || []).map(function (w) {
      var q = w.rect, s = 'x="' + q[0] + '" y="' + q[1] + '" width="' + (q[2] - q[0]) + '" height="' + (q[3] - q[1]) + '"';
      return w.src ? '<image href="' + w.src + '" ' + s + ' preserveAspectRatio="none"/>'
        : '<rect ' + s + ' fill="#2A3342" stroke="#7C8798" stroke-dasharray="10 8" stroke-width="3"/>' +
          text((q[0] + q[2]) / 2, (q[1] + q[3]) / 2 + 10 * k, 'ワイプ', 30 * k, { color: 'sub' }).replace('class="z" ', '');
    }).join('');
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H +
      '" style="display:block" font-family="' + esc(th.font) + '"><rect width="' + W + '" height="' + H + '" fill="' + th.bg + '"/>' +
      nodes.map(function (n) { return '<g class="n">' + n.svg + '</g>'; }).join('') + wipes + '</svg>';
    return { svg: svg, nodes: nodes, area: A };
  }

  /* 折れ線を先頭から割合 f だけ描く */
  function partial(P, f) {
    var L = 0, s = [], i, rest, o = [P[0]];
    for (i = 1; i < P.length; i++) { s.push(Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1])); L += s[i - 1]; }
    rest = L * f;
    for (i = 1; i < P.length; i++) {
      if (rest >= s[i - 1] - 1e-6) { o.push(P[i]); rest -= s[i - 1]; } else {
        var q = rest / s[i - 1];
        o.push([P[i - 1][0] + (P[i][0] - P[i - 1][0]) * q, P[i - 1][1] + (P[i][1] - P[i - 1][1]) * q]); break;
      }
    }
    return o;
  }
  var pt = function (P) { return P.map(function (p) { return p[0].toFixed(2) + ',' + p[1].toFixed(2); }).join(' '); };

  function mount(el, plan, fig, opt) {
    var b = build(plan, fig, opt || {});
    el.innerHTML = b.svg;
    var G = Array.prototype.slice.call(el.querySelectorAll('g.n')), len = fig.end - fig.start;

    function frame(t) {
      var sig = '';
      b.nodes.forEach(function (n, i) {
        var g = G[i], c = g.firstElementChild, f = ease((t - n.at) / (n.d || { rise: 0.42, fade: 0.42, draw: 0.45, grow: 0.6 }[n.fx] || 0.42)), op = f, tr = '';
        if (n.fx === 'rise') tr = 'translate(0 ' + ((1 - f) * 26).toFixed(2) + ')';
        if (n.fx === 'none') op = t >= n.at ? 1 : 0;
        if (n.fx === 'grow') {
          var q = n.box, s = Math.max(f, 1e-4).toFixed(5), v = n.grow === 'bottom' || n.grow === 'top';
          var ox = n.grow === 'right' ? q[0] + q[2] : q[0], oy = n.grow === 'bottom' ? q[1] + q[3] : q[1];
          op = f > 0 ? 1 : 0;
          tr = 'translate(' + ox + ' ' + oy + ') scale(' + (v ? '1 ' + s : s + ' 1') + ') translate(' + -ox + ' ' + -oy + ')';
        }
        if (n.pts) {
          op = f > 0.02 ? 1 : 0;
          var P = partial(n.pts, Math.max(f, 0.02)), e = P[P.length - 1], p = P[P.length - 2];
          c.setAttribute('points', pt(P)); sig += pt(P);
          if (n.head) {
            var a = Math.atan2(e[1] - p[1], e[0] - p[0]), h = n.head, ux = Math.cos(a), uy = Math.sin(a);
            var tx = e[0] + ux * h * 0.2, ty = e[1] + uy * h * 0.2, bx = tx - ux * h, by = ty - uy * h;
            g.children[1].setAttribute('points', pt([[tx, ty], [bx - uy * h / 2, by + ux * h / 2], [bx + uy * h / 2, by - ux * h / 2]]));
          }
        }
        if (n.keys && n.keys.length) {
          var cur = Object.assign({}, n.base);
          n.keys.forEach(function (q) { var m = ease((t - q.t) / q.d); Object.keys(q.v).forEach(function (z) { cur[z] += (q.v[z] - cur[z]) * m; }); });
          [['x', 'x'], ['y', 'y'], ['width', 'w'], ['height', 'h']].forEach(function (z) { var s = Math.max(0, cur[z[1]]).toFixed(2); c.setAttribute(z[0], s); sig += s + ' '; });
        }
        var sc = 1;
        n.pulse.forEach(function (q) { var u = (t - q) / 0.7; if (u > 0 && u < 1) sc += (n.amp || 0.055) * Math.sin(Math.PI * u); });
        if (sc !== 1 && n.c) tr += ' translate(' + n.c[0] + ' ' + n.c[1] + ') scale(' + sc.toFixed(4) + ') translate(' + -n.c[0] + ' ' + -n.c[1] + ')';
        if (n.out !== undefined) op *= 1 - ease((t - n.out) / 0.25);
        g.setAttribute('transform', tr); g.setAttribute('opacity', op.toFixed(3));
        sig += '|' + tr + op.toFixed(3);
      });
      return sig;
    }
    function check(all) {
      var o = [], A = b.area, svg = el.firstElementChild.getBoundingClientRect(), k = plan.frame[0] / svg.width, T = [];
      G.forEach(function (g) {
        if (+g.getAttribute('opacity') < 0.01) return;
        Array.prototype.forEach.call(g.querySelectorAll('.z'), function (e) {
          var q = e.getBoundingClientRect(), x0 = (q.left - svg.left) * k, y0 = (q.top - svg.top) * k, x1 = x0 + q.width * k, y1 = y0 + q.height * k;
          var name = e.textContent || (g.textContent ? '「' + g.textContent + '」の枠' : e.tagName);
          if (q.width < 1 && q.height < 1) return;
          if (x0 < A[0] - 1 || y0 < A[1] - 1 || x1 > A[2] + 1 || y1 > A[3] + 1) o.push('描画エリアの外: ' + name + ' ' + [x0, y0, x1, y1].map(Math.round));
          if (all && e.dataset.max && e.getBBox().width > +e.dataset.max) o.push('文字が枠より長い: ' + name + ' ' + Math.round(e.getBBox().width) + ' > ' + Math.round(+e.dataset.max));
          if (all && e.tagName === 'text') T.push([name, x0, y0, x1, y1]);
        });
      });
      for (var i = 0; i < T.length; i++) for (var j = i + 1; j < T.length; j++) {
        var w = Math.min(T[i][3], T[j][3]) - Math.max(T[i][1], T[j][1]), h = Math.min(T[i][4], T[j][4]) - Math.max(T[i][2], T[j][2]);
        if (w > 2 && h > 0.45 * Math.min(T[i][4] - T[i][2], T[j][4] - T[j][2])) o.push('文字の重なり: ' + T[i][0] + ' / ' + T[j][0]);
      }
      return o;
    }
    /* 時刻の付け方の点検。語りと図がずれる原因を、描く前に見つける */
    function lint() {
      var o = [], last = 0;
      b.nodes.forEach(function (n) {
        var name = (n.svg.match(/>([^<>]+)<\/text>/) || [])[1] || n.fx;
        if (n.at < -0.01) o.push('開始より前に出る部品: ' + name);
        if (n.at > len) o.push('終わりまでに出ない部品: ' + name);
        if (n.out === undefined) last = Math.max(last, n.at);
      });
      if (len - last < 1.5) o.push('最後の部品が出てから ' + (len - last).toFixed(1) + ' 秒で終わる。1.5秒以上は残す');
      return o;
    }
    return { frame: frame, draft: function () { return frame(1e6); }, check: check, lint: lint, length: len };
  }
  root.Zukai = { mount: mount, build: build, theme: THEME };
})(typeof window !== 'undefined' ? window : globalThis);
