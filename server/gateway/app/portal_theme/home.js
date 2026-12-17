(() => {
  "use strict";
  const $ = s => document.querySelector(s);
  const mast = $(".mast");
  const menu = $("#menu");
  const nav = Array.from(document.querySelectorAll("#navigation a[href^='#']"));
  const panels = nav.map(a => $(a.hash));
  const start = $("#start");
  function toggleMenu(open) {
    menu.setAttribute("aria-expanded", String(open));
    mast.classList.toggle("open", open);
  }
  menu.addEventListener("click", event => {
    const open = !mast.classList.contains("open");
    toggleMenu(open);
    if (open && event.detail === 0) nav[0].focus();
  });
  document.addEventListener("click", e => {
    if (!menu.contains(e.target)) {
      toggleMenu(false);
      const anchor = e.target.closest("#navigation a[href^='#']");
      if (anchor) $(anchor.hash).focus({preventScroll:true});
    }
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && mast.classList.contains("open")) {
      toggleMenu(false);
      menu.focus();
    }
  });
  mast.addEventListener("focusout", e => {
    if (e.relatedTarget && !mast.contains(e.relatedTarget)) toggleMenu(false);
  });
  function syncNavigation() {
    const top = mast.offsetHeight + 60;
    const rects = panels.map(el => el.getBoundingClientRect());
    let current = 0;
    const end = Math.ceil(scrollY + innerHeight) >= document.documentElement.scrollHeight - 2;
    rects.forEach((r, i) => {
      if (r.top <= top || (end && r.top < innerHeight)) current = i;
    });
    // On wide screens both editorial columns share the same scroll position.
    if ((current === 3 && Math.abs(rects[3].top - rects[2].top) < 3) || end) {
      const selected = nav.findIndex(a => a.hash === location.hash);
      if (selected > 0 && rects[selected].top < innerHeight && rects[selected].bottom > top) {
        current = selected;
      } else if (current === 3 && Math.abs(rects[3].top - rects[2].top) < 3) current = 2;
    }
    const condensed = start.getBoundingClientRect().bottom < top - 60;
    mast.classList.toggle("solid", scrollY > 30);
    mast.classList.toggle("condensed", condensed);
    nav.forEach((a, i) => {
      if (i === current && !a.hasAttribute("aria-current")) a.setAttribute("aria-current","location");
      if (i !== current && a.hasAttribute("aria-current")) a.removeAttribute("aria-current");
    });
  }
  let pending = false;
  function updateNav() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; syncNavigation(); });
  }
  ["scroll","resize","hashchange","pageshow"].forEach(name => addEventListener(name,updateNav,{passive:true}));
  syncNavigation();

  // No employee lookup or cookies on initial render. Drop the list on logout,
  // tab changes and history restoration; never persist it on this device.
  const recent = $("#recent"), mine = $("#mine"), mineTab = $("#mine-tab"), recentTab = $("#recent-tab");
  let controller;
  const item = (tag, value, kind) => {
    const el = document.createElement(tag);
    if (kind) el.className = kind;
    el.textContent = value;
    return el;
  };
  function showList(personal) {
    if (!personal && mine.hidden) return;
    controller?.abort();
    controller = null;
    mine.replaceChildren();
    mine.hidden = !personal;
    // Retain the column height when the shorter signed-out panel replaces it.
    recent.classList.toggle("inactive",personal);
    recent.inert = personal;
    recent.setAttribute("aria-hidden",String(personal));
    mineTab.setAttribute("aria-pressed",String(personal));
    recentTab.setAttribute("aria-pressed",String(!personal));
  }
  function showLogin() {
    const link = item("a","进入网页版登录 ↗");
    link.href = "/maimi/web/";
    const status = item("div","","empty");
    status.append(item("h3","查看我的模型"),item("p","登录后可查看你的可用模型和默认选项。","hint"),link);
    mine.replaceChildren(status);
  }
  async function loadModels() {
    showList(true);
    if (location.protocol === "file:") return showLogin();
    const req = controller = new AbortController();
    const timeout = setTimeout(() => req.abort(), 10000);
    mine.append(item("p","正在读取你的模型列表…","hint"));
    try {
      const res = await fetch("/v1/personal-model/models", {
        credentials:"same-origin", cache:"no-store", redirect:"error",
        headers:{Accept:"application/json"}, signal:req.signal
      });
      if (controller !== req) return;
      if (res.status === 401) return showLogin();
      if (res.status === 403) {
        mine.replaceChildren(item("p","当前账号暂无模型访问权限。","hint"));
        return;
      }
      if (!res.ok) throw new Error();
      const {data,default_model} = await res.json();
      if (controller !== req) return;
      if (!Array.isArray(data)) throw new Error();
      const rows = document.createDocumentFragment();
      for (const model of data) {
        if (typeof model?.id !== "string" || !model.id) continue;
        const row = item("div","","model"), text = item("div","");
        text.append(item("h3",model.name || model.id));
        if (model.name && model.name !== model.id) text.append(item("p",model.id));
        row.append(text);
        if (default_model === model.id) row.append(item("span","默认","default"));
        rows.append(row);
      }
      mine.replaceChildren(rows.childNodes.length ? rows : item("p","当前账号还没有分配模型。","hint"));
    } catch {
      if (controller !== req) return;
      const retry = item("button","重新获取");
      retry.type = "button";
      retry.addEventListener("click",loadModels);
      mine.replaceChildren(item("p","暂时无法读取模型列表。","hint"), retry);
    } finally { clearTimeout(timeout); }
  }
  mineTab.hidden = false;
  mineTab.addEventListener("click", () => {
    if (mine.hidden) loadModels();
  });
  recentTab.addEventListener("click", () => showList(false));
  addEventListener("pagehide", () => showList(false));

  const stage = $("#space"), canvas = $("#stars"), ctx = canvas.getContext("2d");
  const video = $("#orbit"), still = $("#still"), motion = $("#motion");
  const options = [...document.querySelectorAll(".selector button")];
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const economy = navigator.connection?.saveData || /(^|-)2g$/.test(navigator.connection?.effectiveType || "");
  let paused = reduced.matches || economy, visible = true, playing = false;
  let ready = document.readyState === "complete";
  let scene = 0, choice = 0, frame = 0, last = 0, elapsed = 0, w, h;
  // Store the fine dust as one texture. Only the closer layers need projecting
  // every frame. The projection origin follows the actual sky on narrow screens.
  const sky = $(".sky");
  const particles = [], rand = Math.random;
  const fine = $("#dust");
  const arms = [];
  const glints = ["#79deff","#acaaff","#ffce88"].map(tint => {
    const s = document.createElement("canvas");
    s.width = s.height = 56;
    const c = s.getContext("2d");
    if (!c) return null;
    const g = c.createRadialGradient(28,28,0,28,28,28);
    g.addColorStop(0,"#ffffff");
    g.addColorStop(.074,"#f9ffff");
    g.addColorStop(.14,tint+"af");
    g.addColorStop(.3,tint+"42");
    g.addColorStop(1,tint+"00");
    c.fillStyle = g;
    c.fillRect(0,0,56,56);
    return s;
  });
  let cx, cy, depth, px = 0, py = 0, tx = 0, ty = 0;
  let meteor = null, nextFlight = 2.3;
  function resize() {
    if (!ctx) return;
    const bounds = stage.getBoundingClientRect(), image = sky.getBoundingClientRect();
    cx = image.left - bounds.left + image.width / 2;
    cy = image.top - bounds.top + image.height / 2;
    depth = Math.min(image.height, image.width * .63);
    w = stage.clientWidth;
    h = stage.clientHeight;
    const scale = Math.min(1.5,devicePixelRatio || 1,Math.sqrt(2250000/(w*h)));
    canvas.width = Math.round(w*scale);
    canvas.height = Math.round(h*scale);
    ctx.setTransform(scale,0,0,scale,0,0);
    fine.width = canvas.width;
    fine.height = canvas.height;
    const dust = fine.getContext("2d");
    if (dust) {
      dust.setTransform(scale,0,0,scale,0,0);
      dust.fillStyle = "#def3ff";
      for (let i=0; i<Math.min(w*h/220,9000); i++) {
        const size = .32 + rand()**3*1.02;
        dust.globalAlpha = .08 + rand()**2*.6;
        dust.fillRect(rand()*w,rand()*h,size,size);
      }
    }
    // Sample the galaxy's two spiral arms in their own inclined orbital plane.
    arms.length = 0;
    for (let i=0; i<Math.min(850, w*h/1210); i++) {
      const u = rand(), radius = .09 + u*.32;
      arms.push({radius, angle: 1.2 + Math.PI*(i%2) - u*3.1 + (rand()+rand()-1)*.53,
        speed: .032 / Math.sqrt(radius), phase: rand()*Math.PI*2, size: .45+rand()**2*1.09});
    }
    const count = Math.min(970,Math.round(w*h/1330));
    particles.length = 0;
    for (let i=0; i<count; i++) {
      particles.push({x:rand()-cx/w, y:rand()-cy/h, z:rand(), size:.38+rand()**4*.91,
        phase:rand()*2*Math.PI, rate:.5+rand()*1.2, glow:i%13 ? null : glints[i%3]});
    }
    paint(0);
  }
  function shootingStar() {
    if (!meteor && elapsed >= nextFlight) {
      meteor = {time:elapsed, x:cx+(rand()-.18)*depth*.7, y:cy-depth*(.24+rand()*.12)};
      nextFlight = elapsed+11+rand()*10;
    }
    if (!meteor) return;
    const t = (elapsed-meteor.time)/1.5;
    if (t>=1) { meteor=null; return; }
    const x=meteor.x-depth*.46*t, y=meteor.y+depth*.23*t;
    const tail=depth*.16;
    const shade=ctx.createLinearGradient(x,y,x+tail,y-tail*.5);
    shade.addColorStop(0,"#edffff");
    shade.addColorStop(.26,"#a3eaff90");
    shade.addColorStop(1,"#7acaff00");
    ctx.globalAlpha=.84*Math.sin(t*Math.PI);
    ctx.strokeStyle=shade;
    ctx.lineWidth=1.2;
    ctx.beginPath();
    ctx.moveTo(x,y);
    ctx.lineTo(x+tail,y-tail*.5);
    ctx.stroke();
    if (glints[0]) ctx.drawImage(glints[0],x-10,y-10,20,20);
  }
  function orbitDust() {
    if (scene !== 0) return;
    const loop = Number.isFinite(video.duration) && video.duration > 0 ? video.currentTime/video.duration : 0;
    const tilt = .64-.18*Math.sin(Math.PI*loop);
    ctx.fillStyle = "#b9e4ff";
    for (const p of arms) {
      const angle = p.angle + p.speed*elapsed;
      const dx = Math.cos(angle)*p.radius, dz = Math.sin(angle)*p.radius;
      const perspective = depth / (1-.65*dz);
      const x = cx + perspective*(dx*.955 - dz*tilt*.3);
      const y = cy + perspective*(dx*.3 + dz*tilt*.955);
      ctx.globalAlpha = .47 + .32*Math.cos(elapsed*1.3+p.phase);
      ctx.fillRect(x,y,p.size,p.size);
    }
  }
  function paint(dt) {
    if (!ctx) return;
    elapsed += dt;
    px += (tx-px)*dt*3;
    py += (ty-py)*dt*3;
    ctx.clearRect(0,0,w,h);
    orbitDust();
    for (const p of particles) {
      p.z = (p.z + 1 - dt*.022) % 1;
      const inv = 1/(.3+p.z);
      const x = cx + (p.x*w + 10*Math.sin(elapsed*.16)+px)*inv;
      const y = cy + (p.y*h + 6*Math.cos(elapsed*.12)+py)*inv;
      if (x < -10 || x > w+10 || y < -10 || y > h+10) continue;
      const r = p.size*inv;
      ctx.globalAlpha = (.59+.35*Math.sin(elapsed*p.rate+p.phase))*Math.min(1, p.z*7, (1-p.z)*5);
      if (p.glow) {
        const extent = 6+r*8;
        ctx.drawImage(p.glow,x-extent,y-extent,extent*2,extent*2);
      } else {
        ctx.fillStyle = p.phase>4.7 ? "#8feeff" : "#f4f7ff";
        ctx.fillRect(x,y,r,r);
      }
    }
    shootingStar();
    ctx.globalAlpha = 1;
  }
  document.addEventListener("pointermove", e => {
    if (playing && e.pointerType === "mouse") {
      tx = (e.clientX/innerWidth-.5)*14;
      ty = (e.clientY/innerHeight-.5)*10;
    }
  },{passive:true});
  function tick(now) {
    if (!playing) return;
    if (now-last >= (economy ? 50 : 32)) {
      paint(Math.min((now-last)/1000,.065));
      last = now;
    }
    frame = requestAnimationFrame(tick);
  }
  function sync() {
    const label = paused ? "播放背景动效" : "暂停背景动效";
    motion.classList.toggle("paused",paused);
    motion.setAttribute("aria-label",label);
    motion.title = label;
    const active = visible && !document.hidden && !paused;
    if (active && ready && scene === 0) {
      if (!video.hasAttribute("src")) video.src = video.dataset.src;
      video.play().catch(() => { if (video.paused) video.classList.remove("playing"); });
    } else video.pause();
    if (active !== playing) {
      playing = active;
      cancelAnimationFrame(frame);
      if (active && ctx) frame = requestAnimationFrame(tick);
    }
  }
  video.addEventListener("playing", () => video.classList.toggle("playing", scene === 0));
  video.addEventListener("error", () => video.classList.remove("playing"));
  options.forEach((button,index) => button.addEventListener("click",async () => {
    const id = ++choice;
    if (index === scene) {
      $(".scene-caption").textContent = button.getAttribute("aria-label");
      return;
    }
    const image = new Image();
    image.src = button.dataset.src;
    try { await image.decode(); }
    catch { if (id === choice) $(".scene-caption").textContent = "背景加载失败"; return; }
    if (id !== choice) return;
    scene = index;
    // Crossfade the decoded stills. Keep the active video until its
    // replacement is painted, even when the next image loads slowly.
    const fade = !paused && !reduced.matches && typeof still.animate === "function";
    if (fade) {
      const old = still.cloneNode(false);
      old.removeAttribute("id");
      old.removeAttribute("fetchpriority");
      still.before(old);
      still.animate([{opacity:0},{opacity:1}],{duration:540,easing:"ease-out"}).finished
        .catch(() => {}).finally(() => old.remove());
    }
    still.src = image.src;
    if (!playing) paint(0);
    video.classList.remove("playing");
    options.forEach((b,i) => b.setAttribute("aria-pressed",String(i === scene)));
    $(".scene-caption").textContent = button.getAttribute("aria-label");
    sync();
  }));
  motion.addEventListener("click", () => { paused = !paused; sync(); });
  reduced.addEventListener("change", () => { paused = reduced.matches || economy; sync(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) showList(false);
    sync();
  });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(entries => {
      visible = entries[0].isIntersecting;
      sync();
    }).observe(stage);
  }
  if (window.ResizeObserver) new ResizeObserver(() => {
    if (stage.clientWidth !== w || stage.clientHeight !== h) resize();
  }).observe(stage);
  else addEventListener("resize",resize,{passive:true});
  addEventListener("load", () => { ready = true; sync(); }, {once:true});
  $(".scenes").hidden = false;
  resize();
  sync();
})();
