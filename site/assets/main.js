/* The page works without this file: it adds the moving parts. No dependencies, no requests. */
{
  const $ = (q, root = document) => root.querySelector(q);
  const $$ = (q, root = document) => [...root.querySelectorAll(q)];
  const root = document.documentElement;
  const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const quiet = matchMedia('(prefers-reduced-motion: reduce)');
  const still = () => quiet.matches;
  const say = (el, text) => { if (el.textContent !== text) el.textContent = text; };
  const fill = (text, values) => text.replace(/\{(\w)\}/g, (_, k) => values[k]);

  root.classList.toggle('still', still());
  quiet.addEventListener('change', () => { root.classList.toggle('still', still()); wake(); });

  /* ---------- Hero: move the agent, then draw the box that holds it ---------- */
  const hero = $('.hero'), stage = $('.stage'), box = $('.box'), toggle = $('#guard'), cue = $('#cue');
  const files = $$('.file').map(el => ({ el, id: el.className.match(/f-(\w+)/)[1], text: $('small', el).textContent, since: 0 }));
  // What a policy can grant. The rest is denied by the profile whatever the policy says.
  const GRANTABLE = ['src', 'docs'];
  const play = { held: false, refused: 0, room: null, rect: null, want: null, until: 0, tour: 0, tourAt: 0, drag: null, steered: false };
  const half = () => (innerWidth > 900 ? 40 : 28);
  const center = f => ({ x: (f.l + f.r) / 2, y: (f.t + f.b) / 2 });

  const measure = () => {
    const s = stage.getBoundingClientRect();
    for (const f of files) {
      const r = $('span', f.el).getBoundingClientRect();
      f.box = r.width ? { l: r.left - s.left, r: r.right - s.left, t: r.top - s.top, b: r.bottom - s.top } : null;
    }
  };
  const tell = (key, values = {}) => {
    const text = fill(cue.dataset[key], values);
    if (cue.textContent === text) return;
    if (cue.dataset.now !== key) { cue.classList.remove('turn'); void cue.offsetWidth; cue.classList.add('turn'); }
    cue.dataset.now = key;
    cue.textContent = text;
  };
  const count = () => {
    const seen = files.filter(f => f.box && f.id !== 'src'), read = seen.filter(f => f.el.classList.contains('read')).length;
    if (play.held) return play.refused ? tell('refused', { n: play.refused }) : tell('held');
    if (read >= 3) return tell(matchMedia('(hover: hover)').matches ? 'draw' : 'tap');
    return read ? tell('opened', { n: read, m: seen.length }) : tell('move');
  };
  const paint = (r, state) => {
    box.className = `box ${state}`;
    if (r) for (const k of ['left', 'top', 'width', 'height']) box.style[k] = `${r[k]}px`;
  };
  const guard = rect => {
    const wall = clamp(innerWidth * .016, 13, 26);
    box.style.setProperty('--wall', `${wall}px`);
    Object.assign(play, { held: true, refused: 0, rect });
    const h = half();
    play.room = { l: rect.left + wall + h, r: rect.left + rect.width - wall - h, t: rect.top + wall + h, b: rect.top + rect.height - wall - h };
    paint(rect, 'shut');
    for (const f of files) {
      const c = f.box && center(f.box);
      f.inside = !!c && c.x > rect.left && c.x < rect.left + rect.width && c.y > rect.top && c.y < rect.top + rect.height;
      f.since = 0;
      f.el.classList.remove('read', 'denied');
    }
    if (still()) for (const f of files) if (!(f.inside && GRANTABLE.includes(f.id))) mark(f, 'denied');
    after();
  };
  const release = () => {
    Object.assign(play, { held: false, refused: 0, room: null });
    paint(null, '');
    files.forEach(f => { f.el.classList.remove('read', 'denied'); say($('small', f.el), f.text); });
    after();
  };
  const after = () => {
    hero.classList.toggle('held', play.held);
    $('.if-open').toggleAttribute('aria-hidden', play.held);
    $('.if-held').toggleAttribute('aria-hidden', !play.held);
    toggle.setAttribute('aria-pressed', play.held);
    $('b', toggle).textContent = play.held ? toggle.dataset.release : toggle.dataset.guard;
    $('#said').textContent = play.held ? toggle.dataset.saidHeld : toggle.dataset.saidOpen;
    count();
    wake();
  };
  const mark = (f, state) => {
    say($('small', f.el), state === 'denied' ? 'Permission denied' : f.text);
    f.el.classList.add(state);
  };
  const refuse = (f, now) => {
    if (now - f.since < 1400) return;
    f.since = now;
    play.refused++;
    mark(f, 'denied');
    setTimeout(() => f.el.classList.remove('denied'), 1250);
    if (f.inside) tell('shut'); else count();
  };
  const standard = () => {               // the box the button draws: around the project
    const f = files[0].box, wide = innerWidth > 900, w = wide ? 330 : 236, h = wide ? 270 : 206, c = center(f);
    return { left: clamp(c.x - w / 2, 8, stage.clientWidth - w - 8), top: clamp(c.y - h / 2, 8, stage.clientHeight - h - 8), width: w, height: h };
  };
  toggle.hidden = false;
  toggle.addEventListener('click', () => { measure(); if (play.held) release(); else guard(standard()); });

  const local = e => { const s = stage.getBoundingClientRect(); return { x: e.clientX - s.left, y: e.clientY - s.top }; };
  hero.addEventListener('pointerdown', e => {
    if (e.target.closest('a, button') || e.button) return;
    const p = local(e);
    if (e.pointerType === 'mouse' || e.pointerType === 'pen') play.drag = { from: p, on: false };
    else { play.want = p; play.until = performance.now() + 3200; wake(); }
  });
  addEventListener('pointermove', e => {
    if (e.pointerType === 'touch') return;
    const p = local(e);
    if (play.drag) {
      const a = play.drag.from, r = { left: Math.min(a.x, p.x), top: Math.min(a.y, p.y), width: Math.abs(p.x - a.x), height: Math.abs(p.y - a.y) };
      if (play.drag.on || Math.hypot(r.width, r.height) > 14) { play.drag.on = true; play.drag.rect = r; paint(r, 'drawing'); }
    } else if (e.target.closest?.('.hero')) { play.want = p; play.until = performance.now() + 2600; }
    wake();
  });
  addEventListener('pointerup', () => {
    const d = play.drag;
    play.drag = null;
    if (!d?.on) return;
    measure();
    const need = 2 * half() + 70, r = d.rect;   // room for the walls and for the agent to pace
    if (r.width < need * .6 || r.height < need * .6) return play.held ? paint(play.rect, 'shut') : paint(null, '');
    r.width = Math.max(r.width, need); r.height = Math.max(r.height, need);
    guard(r);
  });

  const heroGoal = now => {
    let aim = play.want && now < play.until ? play.want : null;
    if (play.drag?.on) aim = play.hold ??= aim ?? play.last; else play.hold = null;
    if (!aim) {                          // nobody is steering: it looks around on its own
      const stops = files.filter(f => f.box);
      if (now > play.tourAt) { play.tour = (play.tour + 1) % stops.length; play.tourAt = now + 2100; }
      const c = center(stops[play.tour].box);
      aim = { x: c.x - half() * .4, y: c.y + half() * .9 };
    }
    play.last = aim;
    const r = play.room;
    return { aim, goal: r ? { x: clamp(aim.x, r.l, r.r), y: clamp(aim.y, r.t, r.b) } : { x: clamp(aim.x, 0, stage.clientWidth), y: clamp(aim.y, 0, stage.clientHeight) } };
  };
  const near = (f, p, d) => f.box && p.x > f.box.l - d && p.x < f.box.r + d && p.y > f.box.t - d && p.y < f.box.b + d;
  const meet = (p, aim, goal, now) => {
    for (const f of files) {
      if (!f.box) continue;
      if (!play.held) { if (near(f, p, half() * .7) && !f.el.classList.contains('read')) { mark(f, 'read'); count(); } continue; }
      if (f.inside && GRANTABLE.includes(f.id)) { if (near(f, p, half())) mark(f, 'read'); continue; }
      if (near(f, aim, 26) && Math.hypot(goal.x - p.x, goal.y - p.y) < 14) refuse(f, now);
    }
  };

  /* ---------- The walk: one square from headline to headline, and into each scene ---------- */
  const agent = $('#agent'), seats = $$('main .seat');
  const me = { x: innerWidth * .7, y: innerHeight * .6, s: 80, vx: 0, vy: 0, vs: 0, at: null, prev: null };
  const doorAgent = () => $('.steps li:last-child').classList.contains('now');
  const seat = () => {
    if (hero.getBoundingClientRect().bottom > innerHeight * .5) return hero;
    let best = null;
    for (const el of seats) {
      const r = el.getBoundingClientRect();
      if (!r.width || (el.classList.contains('core') && !doorAgent())) continue;
      if (r.top + r.height / 2 < innerHeight * .74 || !best) best = el;
    }
    return best;
  };
  let running = false, calm = 0;
  const step = now => {
    if (!running) return;
    const at = seat();
    let tx, ty, ts, aim, goal, origin;
    if (at === hero) {
      origin = stage.getBoundingClientRect();
      ({ aim, goal } = heroGoal(now));
      tx = origin.left + goal.x; ty = origin.top + goal.y; ts = half() * 2;
    } else {
      const r = at.getBoundingClientRect();
      tx = r.left + r.width / 2; ty = r.top + r.height / 2; ts = r.width; me.tall = r.height / r.width;
      origin = { left: tx, top: ty };
    }
    if (at === hero) me.tall = 1;
    if (at === me.at) { me.x += origin.left - me.prev.left; me.y += origin.top - me.prev.top; }   // the page moved, not the square
    else { me.at = at; seats.forEach(s => s.classList.toggle('on', s === at)); }
    me.prev = { left: origin.left, top: origin.top };
    const k = at === hero ? .035 : .06, d = at === hero ? .78 : .72;
    me.vx = (me.vx + (tx - me.x) * k) * d; me.vy = (me.vy + (ty - me.y) * k) * d; me.vs = (me.vs + (ts - me.s) * .07) * .7;
    me.x += me.vx; me.y += me.vy; me.s += me.vs;
    if (still()) { me.x = tx; me.y = ty; me.s = ts; me.vx = me.vy = me.vs = 0; }
    if (at === hero) {
      if (play.room && Math.abs(me.x - tx) < 200) {
        me.x = clamp(me.x, origin.left + play.room.l - 3, origin.left + play.room.r + 3);
        me.y = clamp(me.y, origin.top + play.room.t - 3, origin.top + play.room.b + 3);
      }
      meet({ x: me.x - origin.left, y: me.y - origin.top }, aim, goal, now);
    }
    const speed = Math.hypot(me.vx, me.vy), lean = clamp(me.vx * (at === hero ? .5 : 1.1), -24, 24);
    const tall = me.tall ?? 1;
    agent.style.transform = `translate(${me.x}px, ${me.y}px) rotate(${lean.toFixed(2)}deg) scale(${(me.s / 100).toFixed(4)}, ${(me.s * tall / 100).toFixed(4)})`;
    calm = speed < .02 && Math.abs(me.vs) < .02 && at !== hero ? calm + 1 : 0;
    if (calm > 20 || document.hidden || (still() && calm >= 0 && at !== hero)) { running = false; calm = 0; return; }
    requestAnimationFrame(step);
  };
  function wake() { if (!running && !document.hidden) { running = true; requestAnimationFrame(step); } }

  /* ---------- Scrolling: the light of the scene, and the walls ---------- */
  const scenes = $$('main > section'), door = $('.door'), steps = $$('.steps li');
  const walls = { env: $('.r-env'), profile: $('.r-profile'), root: $('.r-root'), room: $('.r-room') };
  const scroll = () => {
    const mid = innerHeight * .5;
    const here = scenes.findLast(s => s.getBoundingClientRect().top < mid);
    root.classList.toggle('dark', !!here?.hasAttribute('data-dark'));
    if (!still()) {
      const r = door.getBoundingClientRect(), p = clamp(-r.top / (r.height - innerHeight), 0, 1) * steps.length;
      const now = Math.min(steps.length - 1, Math.floor(p));
      steps.forEach((li, i) => {
        li.classList.toggle('now', i === now); li.classList.toggle('past', i < now);
        const wall = walls[li.dataset.step];
        if (wall) wall.style.setProperty('--off', 1 - clamp((p - i) * 1.5, 0, 1));
      });
    }
    wake();
  };
  addEventListener('scroll', scroll, { passive: true });
  addEventListener('resize', () => {
    measure();
    if (play.held) guard(standard());
    scroll();
  });
  document.addEventListener('visibilitychange', wake);

  /* ---------- The lens: what you see, and what the agent reads ---------- */
  {
    const issue = $('.issue'), button = $('#lens');
    const raw = $('.seen', issue).cloneNode(true);
    raw.className = 'raw';
    raw.setAttribute('aria-hidden', 'true');
    issue.append(raw);
    const look = (x, y) => {
      const r = issue.getBoundingClientRect(), w = Math.min(190, r.width * .3), h = 66;
      const cx = clamp(x, w, r.width - w), cy = clamp(y, h, r.height - h);
      raw.style.setProperty('--l', `${cx - w}px`); raw.style.setProperty('--r', `${r.width - cx - w}px`);
      raw.style.setProperty('--t', `${cy - h}px`); raw.style.setProperty('--b', `${r.height - cy - h}px`);
    };
    const rest = () => look(issue.clientWidth * .3, issue.clientHeight * .82);
    issue.addEventListener('pointermove', e => { const r = issue.getBoundingClientRect(); issue.classList.add('moving'); look(e.clientX - r.left, e.clientY - r.top); });
    issue.addEventListener('pointerleave', () => { issue.classList.remove('moving'); rest(); });
    button.hidden = false;
    button.addEventListener('click', () => {
      const all = issue.classList.toggle('all');
      raw.toggleAttribute('aria-hidden', !all);
      button.setAttribute('aria-pressed', all);
      button.textContent = all ? button.dataset.hide : button.dataset.show;
    });
    rest();
    addEventListener('resize', rest);
    const cells = $('.cells');
    for (let i = 0; i < 25; i++) { const c = document.createElement('i'); c.style.setProperty('--i', i); cells.append(c); }
    new IntersectionObserver(([e], me) => { if (e.isIntersecting) { cells.classList.add('on'); me.disconnect(); } }, { threshold: 1 }).observe(cells);
  }

  /* ---------- Try to get out ---------- */
  {
    const line = $('#line'), input = $('#command'), tally = $('.tally'), status = $('p', tally), all = $('#all');
    const tries = $$('.try').map(el => ({ el, cmd: $('.cmd', el).textContent, keys: el.dataset.keys.split(' '), tab: $(`[data-try="${el.id}"]`) }));
    const done = new Set();
    let turn = 0;
    const size = () => { input.style.width = `${Math.max(1, input.value.length + .4)}ch`; wake(); };
    const report = key => say(status, fill(tally.dataset[key ?? (done.size === tries.length ? 'all' : done.size ? 'some' : 'none')], { n: done.size }));
    const show = t => tries.forEach(o => {
      o.el.classList.toggle('now', o === t);
      o.el.classList.remove('typing', 'half', 'hit');
      o.tab.classList.toggle('now', o === t);
      o.tab.setAttribute('aria-pressed', o === t);
    });
    const fire = async (t, { type = true, pace = 1 } = {}) => {
      const mine = ++turn, over = () => mine !== turn;
      show(t);
      if (!still()) {
        t.el.classList.add('typing');
        if (type) for (let i = 1; i <= t.cmd.length; i++) { input.value = t.cmd.slice(0, i); size(); await wait(Math.min(24, 620 / t.cmd.length) * pace); if (over()) return; }
        else input.value = t.cmd;
        await wait(160 * pace); if (over()) return;
        t.el.classList.replace('typing', 'half');
        await wait(420 * pace); if (over()) return;
        t.el.classList.replace('half', 'hit');
      }
      input.value = t.cmd; size();
      done.add(t); t.tab.classList.add('done');
      report();
    };
    line.hidden = all.hidden = false;
    tries.forEach(t => t.tab.addEventListener('click', () => fire(t)));
    input.addEventListener('input', () => { turn++; size(); });
    input.addEventListener('focus', () => input.select());
    line.addEventListener('click', () => input.focus());
    line.addEventListener('submit', e => {
      e.preventDefault();
      const text = input.value.trim().toLowerCase();
      if (!text) return;
      const hit = tries.find(t => t.cmd.toLowerCase() === text) ?? tries.find(t => t.keys.some(k => text.includes(k)));
      if (hit) return fire(hit, { type: false });
      turn++;
      show(null);
      report(/^(ls|cd|cat|git|npm|make|python3?|node|cargo|go|pytest|claude|vim|code)\b(?!.*(~\/\.|\/etc|\/root|\.\.))/.test(text) ? 'works' : 'unknown');
    });
    all.addEventListener('click', async () => {
      for (const t of tries) { const before = turn; await fire(t, { pace: .32 }); if (turn !== before + 1) return; await wait(still() ? 0 : 130); }
    });
    show(tries[0]);
    input.value = tries[0].cmd;
    size(); report();
  }

  /* ---------- Tabs: the console's pages, also from its own sidebar ---------- */
  for (const list of $$('[data-tabs]')) {
    const tabs = $$('button', list), panels = tabs.map(t => document.getElementById(t.getAttribute('aria-controls')));
    const show = (i, focus) => {
      tabs.forEach((t, n) => { t.setAttribute('aria-selected', n === i); t.tabIndex = n === i ? 0 : -1; panels[n].hidden = n !== i; });
      if (focus) tabs[i].focus();
    };
    list.setAttribute('role', 'tablist');
    tabs.forEach((t, i) => {
      t.setAttribute('role', 'tab');
      panels[i].setAttribute('role', 'tabpanel');
      panels[i].setAttribute('aria-labelledby', t.id);
      t.addEventListener('click', () => show(i));
      t.addEventListener('keydown', e => {
        const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (to === undefined) return;
        e.preventDefault();
        show((to + tabs.length) % tabs.length, true);
      });
    });
    // Where the controls are in the pictures, in their own 1240 by 820 pixels: [page, x, y, width, height].
    const side = [[0, 12, 121, 212, 34], [1, 12, 269, 212, 34], [3, 12, 382, 212, 34]];
    const spots = [[...side, [1, 354, 611, 486, 252]], [...side, [2, 975, 742, 230, 70]], [[1, 1160, 34, 70, 34], [1, 0, 0, 600, 820]], side];
    panels.forEach((panel, n) => {
      const frame = document.createElement('div'), image = $('img', panel);
      frame.className = 'frame';
      image.replaceWith(frame);
      frame.append(image, ...spots[n].filter(([to]) => to !== n).map(([to, x, y, w, h]) => {
        const b = document.createElement('button');
        b.type = 'button'; b.className = 'spot'; b.tabIndex = -1; b.ariaHidden = 'true';   // the tabs above do the same
        Object.assign(b.style, { left: `${x / 12.4}%`, top: `${y / 8.2}%`, width: `${w / 12.4}%`, height: `${h / 8.2}%` });
        b.addEventListener('click', () => show(to));
        return b;
      }));
    });
    show(0);
  }

  /* ---------- Rules: the console's access picker over the real compiler's output ---------- */
  {
    const reach = $('#reach'), rows = $$('.row', reach), out = $('#rules'), why = $('#why-pinned'), refusal = $('#refusal');
    const access = rows.map(r => r.dataset.access);
    const next = (now, key) => {         // console/AccessPicker.qml: W and X imply R; R off is deny
      if (key === 'deny') return now === 'none' ? 'r' : 'none';
      const on = { r: now !== 'none', w: now.includes('w'), x: now.includes('x') };
      if (key === 'r' && on.r) return 'none';
      on[key] = !on[key];
      return 'r' + (on.w ? 'w' : '') + (on.x ? 'x' : '');
    };
    const draw = () => {
      const result = POLICY.results[access.join(',')], bad = typeof result === 'string';
      rows.forEach((row, i) => {
        row.dataset.access = access[i];
        $$('button', row).forEach(b => b.setAttribute('aria-pressed',
          b.value === 'deny' ? access[i] === 'none' : access[i] !== 'none' && access[i].includes(b.value)));
      });
      const before = new Set($$('span', out).map(s => s.textContent));
      out.replaceChildren(...(bad ? [] : result).map(n => {
        const span = document.createElement('span'), text = POLICY.lines[n];
        span.textContent = text;
        span.className = (text.startsWith('audit deny') ? 'deny' : 'allow') + (before.size && !before.has(text) ? ' new' : '') + (text === POLICY.pin ? ' pin' : '');
        return span;
      }));
      refusal.hidden = !bad;
      refusal.textContent = bad ? result : '';
      out.hidden = bad;
      why.hidden = bad || !result.some(n => POLICY.lines[n] === POLICY.pin);
    };
    reach.addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b) return;
      const i = rows.indexOf(b.closest('.row'));
      access[i] = next(access[i], b.value);
      draw();
    });
    draw();
  }

  /* ---------- Tests: every square is one, and opens its source ---------- */
  {
    const field = $('#field'), name = $('#name'), hint = fill(name.dataset.hint, { n: TESTS.list.length });
    const cells = TESTS.list.map(([file, line, test], i) => {
      const a = document.createElement('a');
      a.href = `${TESTS.base}${file}#L${line}`;
      a.tabIndex = i ? -1 : 0;
      a.ariaLabel = test.replace(/^test_/, '').replaceAll('_', ' ');
      return a;
    });
    const point = a => { cells.forEach(c => c.classList.toggle('at', c === a)); name.textContent = a ? a.ariaLabel : hint; };
    let spots = [];
    const swell = (x, y) => spots.forEach(([cx, cy], i) => {
      const k = x === undefined ? 0 : clamp(1 - Math.hypot(cx - x, cy - y) / 170, 0, 1);
      cells[i].style.setProperty('--s', (1 + k * .28).toFixed(3));
      cells[i].style.setProperty('--k', (k * .55).toFixed(3));
    });
    const locate = () => { spots = cells.map(c => [c.offsetLeft + c.offsetWidth / 2, c.offsetTop + c.offsetHeight / 2]); };
    field.append(...cells);
    field.addEventListener('pointerenter', locate);
    field.addEventListener('pointermove', e => {
      const r = field.getBoundingClientRect();
      if (!still()) swell(e.clientX - r.left + field.offsetLeft, e.clientY - r.top + field.offsetTop);
      const a = e.target.closest('a');
      if (a) point(a);
    });
    field.addEventListener('pointerleave', () => { swell(); point(null); });
    field.addEventListener('focusin', e => point(e.target));
    field.addEventListener('focusout', () => point(null));
    field.addEventListener('keydown', e => {
      const i = cells.indexOf(document.activeElement), row = cells.findIndex(c => c.offsetTop > cells[0].offsetTop + 4), wide = row < 0 ? cells.length : row;
      const to = { ArrowRight: i + 1, ArrowLeft: i - 1, ArrowDown: i + wide, ArrowUp: i - wide, Home: 0, End: cells.length - 1 }[e.key];
      if (to === undefined || i < 0) return;
      e.preventDefault();
      const c = cells[clamp(to, 0, cells.length - 1)];
      cells.forEach(o => { o.tabIndex = o === c ? 0 : -1; });
      c.focus();
    });
    point(null);
  }

  /* ---------- Install: on, off, copy ---------- */
  {
    const set = $('#switch'), slot = $('.slot'), copy = $('.copy'), label = $('.sr', copy);
    const pick = b => {
      $$('button', set).forEach(o => { o.setAttribute('aria-pressed', o === b); document.getElementById(o.dataset.for).hidden = o !== b; });
      copy.dataset.copy = b.dataset.for;
      slot.classList.toggle('off', b.dataset.for === 'removal');
      const until = performance.now() + 500, follow = () => { wake(); if (performance.now() < until) requestAnimationFrame(follow); };
      follow();                          // the square stays on its button while the frame opens
    };
    set.hidden = false;
    $$('button', set).forEach(b => b.addEventListener('click', () => pick(b)));
    pick($('button', set));
    copy.hidden = !navigator.clipboard;
    copy.addEventListener('click', async () => {
      await navigator.clipboard.writeText(document.getElementById(copy.dataset.copy).textContent.trim());
      copy.classList.add('done');
      label.textContent = copy.dataset.done;
      setTimeout(() => { copy.classList.remove('done'); label.textContent = copy.dataset.label; }, 1800);
    });
  }

  measure(); count();
  play.tourAt = performance.now() + 4200;  // time to read the first line; it waits by its project
  scroll();
  document.fonts.ready.then(() => { measure(); wake(); });
  addEventListener('load', wake);
}
