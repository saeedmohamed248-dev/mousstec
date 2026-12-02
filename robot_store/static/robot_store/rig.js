/* 🎭 الروبوت الحي — بيحرّك .mrig (robot_store/_rig.html):
 *   الراس بتلف وتميل بزنبرك (فيها ثقل طبيعي)، العيون بتسبق الراس في البصّة وبترمش،
 *   والنور (العيون + لمبة الصدر) بيمشي مع صوت موس وهو بيتكلم.
 * الحالات: idle (بيبص حواليه) • listening (باصص لك ومايل كأنه سامع) • thinking (باصص لفوق، واللمبة بتجري)
 *          • speaking (بيتكلم: حركات صغيرة وإيماءة مع الكلام).
 * الاستخدام: var r = MoussRig(el); r.state('listening'); r.attach(audioEl); r.simulate(true)
 */
(function () {
  'use strict';
  var REDUCE = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function rnd(a, b) { return a + Math.random() * (b - a); }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  function MoussRig(el) {
    if (!el || el._rig) return el && el._rig;
    var head = el.querySelector('.mrig-head'), shade = el.querySelector('.mrig-shade'),
        eyes = el.querySelectorAll('.mrig-eye'), bar = el.querySelector('.mrig-bar i');
    // yaw موجب = الوش بيبص ناحية شمال الشاشة (الحرف اليمين بيبعد)
    var cur = { yaw: 0, pitch: 0, roll: 0, ex: 0, ey: 0, es: 1, glow: 0.85 }, vel = {}, tgt = {};
    for (var k in cur) tgt[k] = cur[k];
    var mode = 'idle', nextLook = 0, nextBlink = performance.now() + rnd(1200, 3000), blink = null,
        last = performance.now(), ctx = null, analyser = null, buf = null, sim = false, level = 0;

    function spring(key, k, c, dt) {
      var v = vel[key] || 0, a = k * (tgt[key] - cur[key]) - c * v;
      v += a * dt; cur[key] += v * dt; vel[key] = v;
    }

    function look(yaw, pitch, roll) {
      if (REDUCE) { yaw = pitch = roll = 0; }
      tgt.yaw = yaw; tgt.pitch = pitch; tgt.roll = roll;
      // العين بتسبق الراس: بتروح ناحية البصّة على طول (والراس بتحصّلها)
      tgt.ex = clamp(-yaw / 18, -1, 1) * 42;
    }

    function plan(now) {
      if (now < nextLook) return;
      if (mode === 'listening') {
        look(rnd(-3, 3), rnd(-4, -2), (Math.random() < 0.5 ? -1 : 1) * rnd(4, 7));
        tgt.ey = 0; tgt.es = 1.1; nextLook = now + rnd(1400, 2600);
      } else if (mode === 'thinking') {
        var side = Math.random() < 0.5 ? -1 : 1;
        look(side * rnd(10, 18), rnd(-7, -4), -side * rnd(2, 4));
        tgt.ey = -28; tgt.es = 0.92; nextLook = now + rnd(800, 1600);
      } else if (mode === 'speaking') {
        look(rnd(-11, 11), rnd(-2, 2), rnd(-3, 3));
        tgt.ey = 0; tgt.es = 1; nextLook = now + rnd(650, 1500);
      } else {
        // idle: ساعات بيبص بعيد، وساعات بيرجع يبص لك
        if (Math.random() < 0.35) look(rnd(-4, 4), rnd(-1, 2), rnd(-1.5, 1.5));
        else look(rnd(-24, 24), rnd(-3, 4), rnd(-2.5, 2.5));
        tgt.ey = rnd(-6, 8); tgt.es = 1; nextLook = now + rnd(1600, 4200);
      }
    }

    function readLevel(now) {
      if (analyser) {
        analyser.getByteTimeDomainData(buf);
        var s = 0;
        for (var i = 0; i < buf.length; i++) { var v = (buf[i] - 128) / 128; s += v * v; }
        return clamp(Math.sqrt(s / buf.length) * 5, 0, 1);
      }
      if (sim) {   // صوت المتصفح مابيدّيناش الموجة — نقلّد مقاطع الكلام
        return clamp(0.2 + 0.7 * Math.abs(Math.sin(now / 95)) * Math.abs(Math.sin(now / 257 + 1.3)), 0, 1);
      }
      return 0;
    }

    function blinkFactor(now) {
      if (!blink && now >= nextBlink && mode !== 'listening') {
        blink = { t0: now, twice: Math.random() < 0.18 };
      }
      if (!blink) return 1;
      var t = now - blink.t0, span = blink.twice ? 420 : 190;
      if (t > span) {
        blink = null;
        nextBlink = now + (mode === 'thinking' ? rnd(900, 2000) : rnd(2200, 5600));
        return 1;
      }
      var p = (t % 210) / 190;                  // قفلة سريعة وفتحة أبطأ
      return p < 0.35 ? 1 - p / 0.35 * 0.92 : 0.08 + (p - 0.35) / 0.65 * 0.92;
    }

    function frame(now) {
      var dt = Math.min(0.05, (now - last) / 1000); last = now;
      plan(now);
      level += (readLevel(now) - level) * 0.35;
      var speaking = mode === 'speaking';
      tgt.glow = mode === 'listening' ? 1 : mode === 'thinking' ? 0.62 + 0.12 * Math.sin(now / 160)
        : speaking ? 0.72 + level * 0.28 : 0.82 + 0.06 * Math.sin(now / 900);
      if (speaking && !REDUCE) tgt.pitch += (level * 3.2 - tgt.pitch * 0.02) * 0.02;   // إيماءة خفيفة مع الكلام

      spring('yaw', 26, 8.5, dt); spring('pitch', 26, 8.5, dt); spring('roll', 22, 8, dt);
      spring('ex', 190, 26, dt); spring('ey', 190, 26, dt); spring('es', 120, 18, dt); spring('glow', 60, 14, dt);

      head.style.transform = 'rotateY(' + cur.yaw.toFixed(2) + 'deg) rotateX(' + cur.pitch.toFixed(2) +
        'deg) rotateZ(' + cur.roll.toFixed(2) + 'deg)';
      var shadeAmt = clamp(Math.abs(cur.yaw) / 26, 0, 1) * 0.42;
      if (shade) {
        shade.style.setProperty('--sr', cur.yaw > 0 ? shadeAmt.toFixed(3) : '0');
        shade.style.setProperty('--sl', cur.yaw < 0 ? shadeAmt.toFixed(3) : '0');
      }
      var open = blinkFactor(now) * (mode === 'thinking' ? 0.72 : 1) * (speaking ? 1 - level * 0.12 : 1);
      // العين اللي ناحية البصّة بتبان أصغر شوية (منظور)
      for (var i = 0; i < eyes.length; i++) {
        var e = eyes[i], near = (i === 0) === (cur.yaw > 0), persp = 1 - (near ? 0 : Math.abs(cur.yaw) / 160);
        e.style.setProperty('--ex', (cur.ex + cur.yaw * -0.9).toFixed(1) + '%');
        e.style.setProperty('--ey', cur.ey.toFixed(1) + '%');
        e.style.setProperty('--es', (cur.es * persp).toFixed(3));
        e.style.setProperty('--open', open.toFixed(3));
        e.style.setProperty('--glow', clamp(cur.glow, 0, 1).toFixed(3));
      }
      if (bar) {
        var bo, bw;
        if (speaking) { bo = 0.45 + level * 0.55; bw = 0.35 + level * 0.65; }
        else if (mode === 'listening') { bo = 0.7 + 0.25 * Math.sin(now / 260); bw = 1; }
        else if (mode === 'thinking') { bo = 0.9; bw = 1; }
        else { bo = 0.32 + 0.12 * Math.sin(now / 1100); bw = 1; }
        bar.style.setProperty('--bo', bo.toFixed(3));
        bar.style.setProperty('--bw', bw.toFixed(3));
      }
      requestAnimationFrame(frame);
    }

    var MOBILE = /iPhone|iPad|iPod|Android/i.test(navigator.userAgent) ||
      (navigator.maxTouchPoints > 1 && /Macintosh/.test(navigator.userAgent));   // آيباد الجديد بيقول ماك
    var api = {
      state: function (s) {
        s = s || 'idle';
        if (s === mode) return;
        mode = s; nextLook = 0;
        el.classList.remove('idle', 'listening', 'thinking', 'speaking');
        el.classList.add(s);
        if (s !== 'speaking') { analyser = null; sim = false; }
      },
      // صوت موس من السيرفر: النور بيمشي مع الموجة الحقيقية
      attach: function (audio) {
        // 🐛 [FIX]: على الموبايل موس كان بيقول أول جملة وبعدها يسكت: المايك بيوقّف الـ AudioContext
        //    (آيفون بيعمله «interrupted»)، والصوت اللي متوصّل عليه بيعدّي وهو واقف = سكوت، ومايرجعش غير بلمسة.
        //    على الموبايل الصوت بيشتغل مباشر من غير Web Audio، والنور بيتحرّك بالمحاكاة.
        if (MOBILE) { sim = true; return; }
        try {
          ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
          if (ctx.state === 'suspended') ctx.resume();
          // 🐛 [FIX]: نفس عنصر الصوت بيتوصل مرة واحدة بس (المرة التانية كانت بترمي خطأ).
          if (!audio._an) {
            var src = ctx.createMediaElementSource(audio), an = ctx.createAnalyser();
            an.fftSize = 512; src.connect(an); an.connect(ctx.destination); audio._an = an;
          }
          buf = new Uint8Array(audio._an.fftSize); analyser = audio._an;
        } catch (e) { sim = true; }
      },
      // 🐛 [FIX]: آيفون: الـ AudioContext لازم يتعمل/يكمّل جوه لمسة، وإلا صوت موس بيعدّي عليه وهو واقف = سكوت.
      unlock: function () {
        try {
          ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
          if (ctx.state === 'suspended') ctx.resume();
        } catch (e) { /* مفيش Web Audio: الصوت بيشتغل عادي من غير موجة */ }
      },
      simulate: function (on) { sim = !!on; }
    };
    el._rig = api;
    el.classList.add('idle');
    requestAnimationFrame(frame);
    return api;
  }

  window.MoussRig = MoussRig;
  document.addEventListener('DOMContentLoaded', function () {
    var all = document.querySelectorAll('.mrig[data-rig]');
    for (var i = 0; i < all.length; i++) MoussRig(all[i]);
  });
})();
