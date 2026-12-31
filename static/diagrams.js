/**
 * Authentic Visual Coaching Engine for Daily Fuel & Iron
 * - Wger Medical-Illustration Layered Anatomical Muscle Charts (Front & Back)
 * - Real 2-Frame Human Form Demonstration + Interactive Tempo Animator
 * - 22-Pattern Articulated Biomechanical Path & Joint-Angle Schematic SVGs
 * - Meal Prep & Plate Composition Flow Diagrams
 */
(() => {
  "use strict";

  let svgUid = 0;
  let demoUid = 0;
  const activeDemoTimers = new Set();

  const WGER_FRONT_IDS = new Set([1, 2, 3, 4, 6, 10, 13, 14]);
  const WGER_BACK_IDS = new Set([5, 7, 8, 9, 11, 12, 15]);

  const WGER_NAMES = {
    1: "Biceps brachii",
    2: "Anterior deltoid",
    3: "Serratus anterior",
    4: "Pectoralis major",
    5: "Triceps brachii",
    6: "Rectus abdominis",
    7: "Gastrocnemius (Calves)",
    8: "Gluteus maximus",
    9: "Trapezius / Upper Back",
    10: "Quadriceps femoris",
    11: "Biceps femoris (Hamstrings)",
    12: "Latissimus dorsi",
    13: "Brachialis",
    14: "External obliques",
    15: "Soleus (Calves)",
  };

  const LEGACY_TO_WGER = {
    chest: [4],
    front_delts: [2],
    side_delts: [2],
    rear_delts: [9],
    biceps: [1, 13],
    triceps: [5],
    forearms: [13],
    core: [6, 14],
    hip_flexors: [10],
    quads: [10],
    calves: [7, 15],
    upper_back: [9],
    lats: [12],
    lower_back: [9, 8],
    glutes: [8],
    hamstrings: [11],
    neck_posture: [9],
  };

  const MOVEMENT_PATTERNS = [
    { id: "barbell_bench", label: "Barbell Bench Press (J-Curve)" },
    { id: "incline_db_press", label: "Incline Dumbbell Press (30°)" },
    { id: "overhead_press", label: "Overhead Press (Vertical Stack)" },
    { id: "lateral_raise", label: "Lateral Raise (Scapular Plane)" },
    { id: "cable_pushdown", label: "Cable Tricep Pushdown" },
    { id: "pull_up", label: "Pull-Up (Dead Hang → Chin Over)" },
    { id: "barbell_row", label: "Barbell Row (45° Flat Torso)" },
    { id: "lat_pulldown", label: "Lat Pulldown (Seated Cable)" },
    { id: "face_pull", label: "Face Pull (90/90 External Rotation)" },
    { id: "hammer_curl", label: "Dumbbell Hammer Curl" },
    { id: "back_squat", label: "Barbell Back Squat (Below Parallel)" },
    { id: "rdl", label: "Romanian Deadlift (Vertical Shins)" },
    { id: "walking_lunge", label: "Walking Lunge (90/90 Stride)" },
    { id: "leg_curl", label: "Prone Leg Curl (Machine Cam)" },
    { id: "calf_raise", label: "Standing Calf Raise (Step Block)" },
    { id: "plank", label: "Forearm Plank (Sag Fault vs Brace)" },
    { id: "push_up", label: "Floor Push-Up (Rigid Plank)" },
    { id: "goblet_squat", label: "Goblet Squat (Sternum DB)" },
    { id: "posture_chin_tuck", label: "Posture: Chin Tuck Glide" },
    { id: "posture_wall_angel", label: "Posture: Wall Angels (W → Y)" },
    { id: "posture_thoracic", label: "Posture: Thoracic Desk Opener" },
    { id: "posture_hip_flexor", label: "Posture: Kneeling Hip Flexor" },
    { id: "general", label: "General Controlled Lift" },
  ];

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function mapLegacyToWger(list) {
    const out = [];
    (list || []).forEach((k) => {
      (LEGACY_TO_WGER[k] || []).forEach((id) => {
        if (!out.includes(id)) out.push(id);
      });
    });
    return out;
  }

  /* ================= 1. WGER ANATOMICAL MUSCLE CHART ================= */
  function renderMuscleMapSVG(exOrPrimary, legacySecondary = []) {
    let wgerPrimary = [];
    let wgerSecondary = [];
    let stabilizers = [];

    if (exOrPrimary && !Array.isArray(exOrPrimary) && typeof exOrPrimary === "object") {
      wgerPrimary = Array.isArray(exOrPrimary.wger_primary) && exOrPrimary.wger_primary.length
        ? exOrPrimary.wger_primary.map(Number)
        : mapLegacyToWger(exOrPrimary.primary_muscles);
      wgerSecondary = Array.isArray(exOrPrimary.wger_secondary)
        ? exOrPrimary.wger_secondary.map(Number)
        : mapLegacyToWger(exOrPrimary.secondary_muscles);
      stabilizers = Array.isArray(exOrPrimary.stabilizers) ? exOrPrimary.stabilizers : [];
    } else {
      wgerPrimary = mapLegacyToWger(exOrPrimary || []);
      wgerSecondary = mapLegacyToWger(legacySecondary || []);
    }

    const primSet = new Set(wgerPrimary.filter((id) => WGER_NAMES[id]));
    const secSet = new Set(wgerSecondary.filter((id) => WGER_NAMES[id] && !primSet.has(id)));

    const frontSec = Array.from(secSet).filter((id) => WGER_FRONT_IDS.has(id));
    const frontPrim = Array.from(primSet).filter((id) => WGER_FRONT_IDS.has(id));
    const backSec = Array.from(secSet).filter((id) => WGER_BACK_IDS.has(id));
    const backPrim = Array.from(primSet).filter((id) => WGER_BACK_IDS.has(id));

    const buildPanel = (label, baseSrc, secIds, primIds) => `
      <div class="wger-panel">
        <div class="wger-panel-label">${label}</div>
        <div class="wger-figure" role="img" aria-label="${label} anatomical musculature">
          <div class="wger-stage">
            <img class="wger-layer wger-base" src="img/wger/${baseSrc}" alt="${label} anatomy base" />
            ${secIds.map((id) => `<img class="wger-layer wger-sec" src="img/wger/secondary/muscle-${id}.svg" alt="" />`).join("")}
            ${primIds.map((id) => `<img class="wger-layer wger-main" src="img/wger/main/muscle-${id}.svg" alt="" />`).join("")}
          </div>
        </div>
      </div>
    `;

    const primNames = Array.from(primSet).map((id) => WGER_NAMES[id]);
    const secNames = Array.from(secSet).map((id) => WGER_NAMES[id]);

    return `
      <div class="diagram-card">
        <div class="diagram-title">Anatomical Muscle Map (Wger Medical Atlas)</div>
        <div class="wger-dual">
          ${buildPanel("FRONT", "muscular_system_front.svg", frontSec, frontPrim)}
          ${buildPanel("BACK", "muscular_system_back.svg", backSec, backPrim)}
        </div>
        <div class="wger-legend">
          <span><i class="wger-swatch prime"></i> Prime Movers</span>
          <span><i class="wger-swatch syn"></i> Synergists</span>
          <span><i class="wger-swatch stab"></i> Isometric Stabilizers</span>
        </div>
        <div class="wger-groups">
          ${primNames.length ? `
            <div class="wger-group-row">
              <span class="wger-group-lbl">Prime Movers:</span>
              <div class="diagram-tags">${primNames.map((n) => `<span class="badge iron">${esc(n)}</span>`).join("")}</div>
            </div>
          ` : ""}
          ${secNames.length ? `
            <div class="wger-group-row">
              <span class="wger-group-lbl">Synergists:</span>
              <div class="diagram-tags">${secNames.map((n) => `<span class="badge amber">${esc(n)}</span>`).join("")}</div>
            </div>
          ` : ""}
          ${stabilizers.length ? `
            <div class="wger-group-row">
              <span class="wger-group-lbl">Stabilizers:</span>
              <div class="diagram-tags">${stabilizers.map((n) => `<span class="badge">${esc(n)}</span>`).join("")}</div>
            </div>
          ` : ""}
        </div>
      </div>
    `;
  }

  /* ================= 2. REAL 2-FRAME HUMAN DEMO, CUSTOM MEDIA & TEMPO ANIMATOR ================= */
  const CUSTOM_MEDIA_RE = /^img\/custom\/[A-Za-z0-9._-]+$/;

  function isSafeCustomMedia(raw) {
    const s = String(raw || "").trim();
    return s && !s.includes("..") && CUSTOM_MEDIA_RE.test(s);
  }

  function renderRealDemoHTML(ex) {
    if (!ex) return "";
    const rawMedia = String(ex.custom_media || "").trim();
    const customMedia = isSafeCustomMedia(rawMedia) ? rawMedia : "";
    const slug = ex.demo_slug ? esc(ex.demo_slug) : "";
    if (!customMedia && !slug) return "";

    const id = `demoAnim-${++demoUid}`;
    const name = esc(ex.name || "Exercise");
    const tempo = esc(ex.tempo || "2-0-1-0");

    const stdInner = slug ? `
        <div class="demo-frames-grid" data-demo-static="${id}">
          <figure class="demo-frame">
            <figcaption class="demo-cap">1. Setup / Start</figcaption>
            <div class="demo-img-box">
              <img src="img/exercises/${slug}/0.jpg" alt="${name} start position" loading="lazy" />
            </div>
          </figure>
          <figure class="demo-frame">
            <figcaption class="demo-cap">2. Peak / Finish</figcaption>
            <div class="demo-img-box">
              <img src="img/exercises/${slug}/1.jpg" alt="${name} peak position" loading="lazy" />
            </div>
          </figure>
        </div>
        <div class="demo-player hidden" data-demo-player="${id}">
          <div class="demo-player-stage">
            <img class="demo-anim-img active" data-frame="0" src="img/exercises/${slug}/0.jpg" alt="${name} start frame" />
            <img class="demo-anim-img" data-frame="1" src="img/exercises/${slug}/1.jpg" alt="${name} peak frame" />
            <div class="demo-phase-pill" data-phase-pill="${id}">1 · Setup / Stretch</div>
          </div>
        </div>
    ` : "";

    if (customMedia) {
      const customSrc = esc(customMedia);
      return `
      <div class="demo-card" id="${id}" data-demo-card="1" data-slug="${slug}" data-tempo="${tempo}">
        <div class="row-between mb-12" style="margin-bottom:10px;">
          <div class="row" style="gap:8px;flex-wrap:wrap;">
            <div class="diagram-title" style="margin:0;">Form Reference</div>
            <span class="badge custom-media-badge">Custom Media</span>
          </div>
          <div class="row" style="gap:6px;flex-wrap:wrap;">
            <span class="badge">Tempo: ${tempo}</span>
            ${slug ? `<button type="button" class="chip-btn" data-media-toggle="${id}">Show Standard Start / Peak</button>` : ""}
            ${slug ? `<button type="button" class="chip-btn active hidden" data-demo-toggle="${id}">▶ Animate Tempo</button>` : ""}
          </div>
        </div>
        <div class="custom-media-stage" data-custom-view="${id}">
          <img src="${customSrc}" alt="${name} custom form media" loading="lazy" />
        </div>
        ${slug ? `<div class="hidden" data-std-view="${id}">${stdInner}</div>` : ""}
      </div>
    `;
    }

    return `
      <div class="demo-card" id="${id}" data-demo-card="1" data-slug="${slug}" data-tempo="${tempo}">
        <div class="row-between mb-12" style="margin-bottom:10px;">
          <div>
            <div class="diagram-title" style="margin:0;">Real Human Demonstration (Start &amp; Peak)</div>
          </div>
          <div class="row" style="gap:6px;">
            <span class="badge">Tempo: ${tempo}</span>
            <button type="button" class="chip-btn active" data-demo-toggle="${id}">▶ Animate Tempo</button>
          </div>
        </div>
        ${stdInner}
      </div>
    `;
  }

  function stopDemoAnimators() {
    activeDemoTimers.forEach((t) => clearInterval(t));
    activeDemoTimers.clear();
  }

  function parseTempoPhaseMs(tempoStr) {
    const m = String(tempoStr || "").match(/^(\d+)-(\d+)-(\d+)-(\d+)$/);
    if (!m) return { startMs: 1300, peakMs: 1100 };
    const ecc = Math.max(1, Number(m[1]));
    const bot = Number(m[2]);
    const con = Math.max(1, Number(m[3]));
    const top = Number(m[4]);
    return {
      startMs: Math.min(2600, Math.max(900, (ecc + bot) * 450)),
      peakMs: Math.min(2200, Math.max(850, (con + top) * 550)),
    };
  }

  function wireDemoAnimators(rootEl) {
    if (!rootEl) return;
    const stopById = {};

    rootEl.querySelectorAll("[data-demo-toggle]").forEach((btn) => {
      let running = false;
      let timerId = null;
      let frameIdx = 0;

      const id = btn.dataset.demoToggle;
      const card = rootEl.querySelector(`#${id}`);
      const staticEl = rootEl.querySelector(`[data-demo-static="${id}"]`);
      const playerEl = rootEl.querySelector(`[data-demo-player="${id}"]`);
      const pillEl = rootEl.querySelector(`[data-phase-pill="${id}"]`);
      if (!card || !staticEl || !playerEl) return;

      const imgs = playerEl.querySelectorAll(".demo-anim-img");
      const { startMs, peakMs } = parseTempoPhaseMs(card.dataset.tempo);

      const stop = () => {
        running = false;
        if (timerId) {
          clearInterval(timerId);
          activeDemoTimers.delete(timerId);
          timerId = null;
        }
        staticEl.classList.remove("hidden");
        playerEl.classList.add("hidden");
        btn.textContent = "▶ Animate Tempo";
      };
      stopById[id] = stop;

      const stepMs = Math.round((startMs + peakMs) / 2);
      btn.onclick = () => {
        if (running) {
          stop();
          return;
        }
        running = true;
        frameIdx = 0;
        staticEl.classList.add("hidden");
        playerEl.classList.remove("hidden");
        btn.textContent = "⏸ Show Both Frames";

        const paint = () => {
          imgs.forEach((im) => im.classList.toggle("active", Number(im.dataset.frame) === frameIdx));
          if (pillEl) {
            pillEl.textContent = frameIdx === 0 ? "1 · Setup / Stretch" : "2 · Peak / Squeeze";
            pillEl.classList.toggle("peak", frameIdx === 1);
          }
        };
        paint();
        timerId = setInterval(() => {
          if (!document.body.contains(card)) {
            stop();
            return;
          }
          frameIdx = frameIdx === 0 ? 1 : 0;
          paint();
        }, stepMs);
        activeDemoTimers.add(timerId);
      };
    });

    rootEl.querySelectorAll("[data-media-toggle]").forEach((btn) => {
      const id = btn.dataset.mediaToggle;
      const customView = rootEl.querySelector(`[data-custom-view="${id}"]`);
      const stdView = rootEl.querySelector(`[data-std-view="${id}"]`);
      const animBtn = rootEl.querySelector(`[data-demo-toggle="${id}"]`);
      if (!customView || !stdView) return;
      let showingStd = false;
      btn.onclick = () => {
        showingStd = !showingStd;
        if (!showingStd && stopById[id]) stopById[id]();
        customView.classList.toggle("hidden", showingStd);
        stdView.classList.toggle("hidden", !showingStd);
        if (animBtn) animBtn.classList.toggle("hidden", !showingStd);
        btn.textContent = showingStd ? "Show Custom Media" : "Show Standard Start / Peak";
        btn.classList.toggle("active", showingStd);
      };
    });
  }

  /* ================= 3. 22-PATTERN BIOMECHANICAL SCHEMATIC SVGS ================= */
  function articulatedFig(p) {
    // Articulated multi-segment torso: head + upper thorax (neck->mid) + lower pelvis (mid->hip)
    const limb = (a, b, w = 5.5, color = "var(--text)") =>
      a && b
        ? `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${color}" stroke-width="${w}" stroke-linecap="round" />`
        : "";
    const mid = p.mid || (p.neck && p.hip ? [(p.neck[0] * 0.56 + p.hip[0] * 0.44), (p.neck[1] * 0.56 + p.hip[1] * 0.44)] : null);
    const torsoColor = p.torsoColor || "var(--iron)";
    return `
      ${p.knee2 ? limb(p.hip, p.knee2, 6, "var(--muted)") + limb(p.knee2, p.foot2, 5, "var(--muted)") : ""}
      ${p.elbow2 ? limb(p.neck, p.elbow2, 5, "var(--muted)") + limb(p.elbow2, p.hand2, 4.5, "var(--muted)") : ""}
      ${limb(p.hip, p.knee, 6.5, "var(--text)")}
      ${limb(p.knee, p.foot, 5.5, "var(--text)")}
      ${p.toe ? limb(p.foot, p.toe, 4.5, "var(--text)") : ""}
      ${mid ? limb(p.neck, mid, 9.5, torsoColor) + limb(mid, p.hip, 8.2, torsoColor) : limb(p.neck, p.hip, 8.5, torsoColor)}
      ${limb(p.neck, p.elbow, 5.5, "var(--text)")}
      ${limb(p.elbow, p.hand, 5, "var(--text)")}
      <circle cx="${p.head[0]}" cy="${p.head[1]}" r="${p.headR || 8.2}" fill="var(--text)" />
      <circle cx="${p.neck[0]}" cy="${p.neck[1]}" r="2.6" fill="var(--surface)" />
      <circle cx="${p.hip[0]}" cy="${p.hip[1]}" r="3" fill="var(--surface)" />
      ${p.knee ? `<circle cx="${p.knee[0]}" cy="${p.knee[1]}" r="2.2" fill="var(--surface)" />` : ""}
    `;
  }

  function barbellEnd(x, y, r = 7) {
    return `<circle cx="${x}" cy="${y}" r="${r}" fill="var(--surface)" stroke="var(--iron)" stroke-width="3" /><circle cx="${x}" cy="${y}" r="2.2" fill="var(--iron)" />`;
  }

  function dumbbellIcon(x, y, horiz = false) {
    if (horiz) {
      return `<line x1="${x - 7}" y1="${y}" x2="${x + 7}" y2="${y}" stroke="var(--iron)" stroke-width="3.5" stroke-linecap="round" />
              <line x1="${x - 7}" y1="${y - 4}" x2="${x - 7}" y2="${y + 4}" stroke="var(--iron)" stroke-width="3" stroke-linecap="round" />
              <line x1="${x + 7}" y1="${y - 4}" x2="${x + 7}" y2="${y + 4}" stroke="var(--iron)" stroke-width="3" stroke-linecap="round" />`;
    }
    return `<line x1="${x}" y1="${y - 6}" x2="${x}" y2="${y + 6}" stroke="var(--iron)" stroke-width="3.5" stroke-linecap="round" />
            <line x1="${x - 4}" y1="${y - 6}" x2="${x + 4}" y2="${y - 6}" stroke="var(--iron)" stroke-width="3" stroke-linecap="round" />
            <line x1="${x - 4}" y1="${y + 6}" x2="${x + 4}" y2="${y + 6}" stroke="var(--iron)" stroke-width="3" stroke-linecap="round" />`;
  }

  function renderMovementSVG(pattern = "general", title = "") {
    const markerId = `arrowHead-${++svgUid}`;
    const warnMarkerId = `arrowWarn-${svgUid}`;

    const arrow = (x1, y1, x2, y2, color = "var(--food)") =>
      `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${color}" stroke-width="2.2" marker-end="url(#${markerId})" />`;
    const curveArrow = (d, color = "var(--food)") =>
      `<path d="${d}" fill="none" stroke="${color}" stroke-width="2.1" stroke-dasharray="3 2" marker-end="url(#${markerId})" />`;
    const guide = (x1, y1, x2, y2, color = "var(--food)") =>
      `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${color}" stroke-width="1.5" stroke-dasharray="4 3" />`;

    let p1 = "";
    let p2 = "";
    let cue1 = "1. Setup & Neutral Spine";
    let cue2 = "2. Peak Alignment & Control";
    const pat = pattern || "general";

    if (pat === "barbell_bench" || pat === "horizontal_push") {
      const bench = (ox) => `
        <rect x="${ox + 44}" y="128" width="96" height="8" rx="3" fill="var(--border)" />
        <line x1="${ox + 58}" y1="136" x2="${ox + 58}" y2="164" stroke="var(--border)" stroke-width="4" />
        <line x1="${ox + 124}" y1="136" x2="${ox + 124}" y2="164" stroke="var(--border)" stroke-width="4" />
        <line x1="${ox + 54}" y1="54" x2="${ox + 54}" y2="164" stroke="var(--border)" stroke-width="3" opacity="0.6" />
      `;
      p1 = `
        ${bench(0)}
        ${articulatedFig({ head: [58, 117], neck: [71, 121], mid: [96, 118], hip: [122, 123], knee: [144, 134], foot: [144, 162], elbow: [73, 93], hand: [71, 64] })}
        ${barbellEnd(71, 61)}
        ${guide(71, 52, 71, 124)}
        ${curveArrow("M 74,64 Q 88,82 91,103")}
      `;
      p2 = `
        ${bench(210)}
        ${articulatedFig({ head: [268, 117], neck: [281, 121], mid: [306, 118], hip: [332, 123], knee: [354, 134], foot: [354, 162], elbow: [298, 135], hand: [301, 108] })}
        ${barbellEnd(301, 105)}
        <path d="M 301,104 Q 297,80 282,62" fill="none" stroke="var(--food)" stroke-width="2.1" stroke-dasharray="3 2" marker-end="url(#${markerId})" />
        <text x="316" y="72" fill="var(--food)" font-size="9.5" font-weight="700">J-curve</text>
      `;
      cue1 = "1. Unrack over shoulders, feet flat";
      cue2 = "2. Touch lower sternum → J-curve up";
    } else if (pat === "incline_db_press" || pat === "incline_push") {
      const incBench = (ox) => `
        <line x1="${ox + 48}" y1="90" x2="${ox + 108}" y2="128" stroke="var(--border)" stroke-width="9" stroke-linecap="round" />
        <rect x="${ox + 104}" y="124" width="38" height="8" rx="3" fill="var(--border)" />
        <line x1="${ox + 72}" y1="108" x2="${ox + 72}" y2="164" stroke="var(--border)" stroke-width="4" />
        <line x1="${ox + 128}" y1="132" x2="${ox + 128}" y2="164" stroke="var(--border)" stroke-width="4" />
      `;
      p1 = `
        ${incBench(0)}
        ${articulatedFig({ head: [60, 82], neck: [72, 92], mid: [92, 106], hip: [112, 120], knee: [142, 128], foot: [144, 162], elbow: [86, 114], hand: [88, 86] })}
        ${dumbbellIcon(88, 83, true)}
        ${arrow(102, 86, 102, 54)}
        <text x="50" y="148" fill="var(--muted)" font-size="9.5" font-weight="700">30°</text>
      `;
      p2 = `
        ${incBench(210)}
        ${articulatedFig({ head: [270, 82], neck: [282, 92], mid: [302, 106], hip: [322, 120], knee: [352, 128], foot: [354, 162], elbow: [288, 66], hand: [290, 40] })}
        ${dumbbellIcon(290, 38, true)}
        ${guide(290, 34, 290, 124)}
      `;
      cue1 = "1. 30° bench, deep upper-pec stretch";
      cue2 = "2. Press vertical over upper chest";
    } else if (pat === "overhead_press" || pat === "vertical_push") {
      p1 = `
        ${articulatedFig({ head: [98, 48], neck: [100, 62], mid: [100, 84], hip: [100, 106], knee: [100, 134], foot: [100, 162], elbow: [114, 82], hand: [111, 61] })}
        ${barbellEnd(111, 59, 6)}
        ${guide(111, 44, 111, 90)}
        ${arrow(128, 72, 128, 34)}
      `;
      p2 = `
        ${articulatedFig({ head: [314, 48], neck: [310, 62], mid: [310, 84], hip: [310, 106], knee: [310, 134], foot: [310, 162], elbow: [310, 42], hand: [310, 22] })}
        ${barbellEnd(310, 20, 6)}
        ${guide(310, 18, 310, 164)}
        <text x="342" y="42" fill="var(--food)" font-size="9" font-weight="700">Head through</text>
      `;
      cue1 = "1. Vertical forearm, chin clear";
      cue2 = "2. Stack overhead over mid-foot";
    } else if (pat === "lateral_raise") {
      p1 = `
        ${articulatedFig({ head: [100, 44], neck: [100, 58], mid: [100, 80], hip: [100, 104], knee: [93, 134], foot: [91, 162], knee2: [107, 134], foot2: [109, 162], elbow: [85, 82], hand: [83, 106], elbow2: [115, 82], hand2: [117, 106] })}
        ${dumbbellIcon(82, 108, false)}
        ${dumbbellIcon(118, 108, false)}
        ${curveArrow("M 74,104 Q 58,86 58,64")}
        ${curveArrow("M 126,104 Q 142,86 142,64")}
      `;
      p2 = `
        ${articulatedFig({ head: [310, 44], neck: [310, 58], mid: [310, 80], hip: [310, 104], knee: [303, 134], foot: [301, 162], knee2: [317, 134], foot2: [319, 162], elbow: [282, 61], hand: [258, 63], elbow2: [338, 61], hand2: [362, 63] })}
        ${dumbbellIcon(255, 63, false)}
        ${dumbbellIcon(365, 63, false)}
        ${guide(248, 59, 372, 59)}
        <text x="310" y="30" text-anchor="middle" fill="var(--food)" font-size="9.5" font-weight="700">20–30° scapular plane · no shrug</text>
      `;
      cue1 = "1. Shoulders down, slight soft elbow";
      cue2 = "2. Raise to shoulder line (scapular)";
    } else if (pat === "cable_pushdown" || pat === "elbow_extension") {
      const tower = (ox) => `
        <rect x="${ox + 42}" y="22" width="8" height="142" rx="2" fill="var(--border)" />
        <circle cx="${ox + 56}" cy="28" r="5" fill="var(--surface)" stroke="var(--iron)" stroke-width="2.5" />
      `;
      p1 = `
        ${tower(0)}
        <line x1="58" y1="32" x2="94" y2="76" stroke="var(--iron)" stroke-width="2" stroke-dasharray="3 2" />
        ${articulatedFig({ head: [120, 46], neck: [120, 60], mid: [120, 82], hip: [122, 105], knee: [118, 134], foot: [116, 162], knee2: [128, 134], foot2: [132, 162], elbow: [116, 86], hand: [94, 76] })}
        <circle cx="116" cy="86" r="6" fill="none" stroke="var(--food)" stroke-width="1.6" stroke-dasharray="2 2" />
        ${arrow(82, 82, 82, 112)}
      `;
      p2 = `
        ${tower(210)}
        <line x1="268" y1="32" x2="320" y2="112" stroke="var(--iron)" stroke-width="2" stroke-dasharray="3 2" />
        ${articulatedFig({ head: [330, 46], neck: [330, 60], mid: [330, 82], hip: [332, 105], knee: [328, 134], foot: [326, 162], knee2: [338, 134], foot2: [342, 162], elbow: [326, 86], hand: [320, 113] })}
        <circle cx="326" cy="86" r="6" fill="none" stroke="var(--food)" stroke-width="1.6" stroke-dasharray="2 2" />
        <text x="296" y="132" fill="var(--food)" font-size="9.5" font-weight="700">Full lockout</text>
      `;
      cue1 = "1. High cable, pin elbows to ribs";
      cue2 = "2. Extend forearms down to lockout";
    } else if (pat === "pull_up" || pat === "vertical_pull") {
      p1 = `
        <line x1="56" y1="26" x2="144" y2="26" stroke="var(--border)" stroke-width="4.5" stroke-linecap="round" />
        ${articulatedFig({ head: [100, 66], neck: [100, 80], mid: [100, 100], hip: [100, 120], knee: [100, 142], foot: [100, 160], elbow: [86, 54], hand: [84, 26], elbow2: [114, 54], hand2: [116, 26] })}
        ${arrow(136, 98, 136, 56)}
      `;
      p2 = `
        <line x1="266" y1="42" x2="354" y2="42" stroke="var(--border)" stroke-width="4.5" stroke-linecap="round" />
        ${articulatedFig({ head: [310, 28], neck: [310, 44], mid: [310, 64], hip: [310, 84], knee: [310, 108], foot: [310, 132], elbow: [284, 64], hand: [292, 42], elbow2: [336, 64], hand2: [328, 42] })}
        ${guide(270, 42, 350, 42)}
        ${arrow(272, 54, 272, 78)}
      `;
      cue1 = "1. Full dead hang, shoulders down";
      cue2 = "2. Chin clearly over bar, elbows down";
    } else if (pat === "barbell_row" || pat === "horizontal_pull") {
      p1 = `
        ${articulatedFig({ head: [134, 66], neck: [120, 74], mid: [98, 88], hip: [78, 102], knee: [90, 134], foot: [88, 162], elbow: [118, 104], hand: [118, 130] })}
        ${barbellEnd(118, 132, 6.5)}
        ${guide(74, 104, 126, 70)}
        ${arrow(138, 128, 138, 96)}
      `;
      p2 = `
        ${articulatedFig({ head: [344, 66], neck: [330, 74], mid: [308, 88], hip: [288, 102], knee: [300, 134], foot: [298, 162], elbow: [302, 72], hand: [312, 98] })}
        ${barbellEnd(312, 100, 6.5)}
        ${guide(284, 104, 336, 70)}
        <text x="310" y="54" text-anchor="middle" fill="var(--food)" font-size="9.5" font-weight="700">Torso stays 45° flat</text>
      `;
      cue1 = "1. 45° flat torso, arms hang vertical";
      cue2 = "2. Pull to lower ribs, squeeze blades";
    } else if (pat === "lat_pulldown") {
      const station = (ox) => `
        <line x1="${ox + 96}" y1="18" x2="${ox + 96}" y2="30" stroke="var(--border)" stroke-width="4" />
        <circle cx="${ox + 96}" cy="24" r="4.5" fill="var(--surface)" stroke="var(--iron)" stroke-width="2" />
        <rect x="${ox + 78}" y="128" width="44" height="7" rx="3" fill="var(--border)" />
        <line x1="${ox + 98}" y1="135" x2="${ox + 98}" y2="164" stroke="var(--border)" stroke-width="4" />
        <rect x="${ox + 106}" y="114" width="22" height="7" rx="3.5" fill="var(--iron)" opacity="0.55" />
      `;
      p1 = `
        ${station(0)}
        <line x1="96" y1="28" x2="96" y2="42" stroke="var(--iron)" stroke-width="2" stroke-dasharray="3 2" />
        <line x1="82" y1="42" x2="110" y2="42" stroke="var(--iron)" stroke-width="3.5" stroke-linecap="round" />
        ${articulatedFig({ head: [96, 72], neck: [96, 86], mid: [96, 104], hip: [96, 122], knee: [126, 126], foot: [128, 162], elbow: [92, 64], hand: [96, 42] })}
        ${arrow(126, 46, 126, 82)}
      `;
      p2 = `
        ${station(210)}
        <line x1="306" y1="28" x2="312" y2="86" stroke="var(--iron)" stroke-width="2" stroke-dasharray="3 2" />
        <line x1="298" y1="86" x2="326" y2="86" stroke="var(--iron)" stroke-width="3.5" stroke-linecap="round" />
        ${articulatedFig({ head: [298, 72], neck: [300, 86], mid: [303, 104], hip: [306, 122], knee: [336, 126], foot: [338, 162], elbow: [304, 112], hand: [312, 86] })}
        ${guide(296, 72, 308, 124)}
      `;
      cue1 = "1. Thighs locked, full lat stretch";
      cue2 = "2. Pull bar to collarbone (15° lean)";
    } else if (pat === "face_pull") {
      const pulley = (ox) => `
        <rect x="${ox + 34}" y="26" width="7" height="138" rx="2" fill="var(--border)" />
        <circle cx="${ox + 45}" cy="64" r="4.5" fill="var(--surface)" stroke="var(--iron)" stroke-width="2" />
      `;
      p1 = `
        ${pulley(0)}
        <line x1="49" y1="64" x2="94" y2="66" stroke="var(--iron)" stroke-width="2.2" stroke-dasharray="3 2" />
        ${articulatedFig({ head: [136, 48], neck: [136, 62], mid: [136, 83], hip: [136, 105], knee: [128, 134], foot: [122, 162], knee2: [146, 134], foot2: [154, 162], elbow: [114, 66], hand: [94, 66] })}
        ${arrow(94, 52, 126, 52)}
      `;
      p2 = `
        ${pulley(210)}
        <line x1="259" y1="64" x2="324" y2="50" stroke="var(--iron)" stroke-width="2.2" stroke-dasharray="3 2" />
        ${articulatedFig({ head: [344, 48], neck: [344, 62], mid: [344, 83], hip: [344, 105], knee: [336, 134], foot: [330, 162], knee2: [354, 134], foot2: [362, 162], elbow: [330, 74], hand: [324, 48] })}
        ${guide(344, 34, 344, 162)}
        <text x="308" y="36" fill="var(--food)" font-size="9" font-weight="700">90/90 rotate</text>
      `;
      cue1 = "1. Eye-level rope, staggered stance";
      cue2 = "2. Pull to brow, rotate thumbs back";
    } else if (pat === "hammer_curl" || pat === "elbow_flexion") {
      p1 = `
        ${articulatedFig({ head: [100, 44], neck: [100, 58], mid: [100, 80], hip: [100, 104], knee: [100, 134], foot: [100, 162], elbow: [100, 84], hand: [101, 110] })}
        ${dumbbellIcon(101, 112, false)}
        <circle cx="100" cy="84" r="5.5" fill="none" stroke="var(--food)" stroke-width="1.5" stroke-dasharray="2 2" />
        ${curveArrow("M 114,108 Q 126,90 120,66")}
      `;
      p2 = `
        ${articulatedFig({ head: [310, 44], neck: [310, 58], mid: [310, 80], hip: [310, 104], knee: [310, 134], foot: [310, 162], elbow: [311, 84], hand: [324, 62] })}
        ${dumbbellIcon(326, 60, false)}
        ${guide(310, 34, 310, 164)}
        <circle cx="311" cy="84" r="5.5" fill="none" stroke="var(--food)" stroke-width="1.5" stroke-dasharray="2 2" />
      `;
      cue1 = "1. Neutral palms-in, elbow pinned";
      cue2 = "2. Curl to front shoulder, zero sway";
    } else if (pat === "back_squat" || pat === "squat") {
      p1 = `
        ${articulatedFig({ head: [100, 42], neck: [98, 56], mid: [98, 78], hip: [96, 100], knee: [100, 132], foot: [98, 162], elbow: [88, 72], hand: [92, 56] })}
        ${barbellEnd(92, 54, 6.5)}
        ${guide(96, 36, 96, 164)}
        ${arrow(124, 70, 124, 110)}
      `;
      p2 = `
        ${articulatedFig({ head: [322, 74], neck: [312, 86], mid: [298, 108], hip: [284, 132], knee: [328, 122], foot: [306, 162], elbow: [302, 102], hand: [306, 86] })}
        ${barbellEnd(306, 84, 6.5)}
        ${guide(306, 62, 306, 164)}
        ${guide(272, 122, 344, 122)}
        <text x="352" y="125" fill="var(--food)" font-size="8.8" font-weight="700">Below</text>
        <text x="352" y="135" fill="var(--food)" font-size="8.8" font-weight="700">parallel</text>
      `;
      cue1 = "1. Bar on traps over mid-foot";
      cue2 = "2. Hip crease BELOW knee parallel";
    } else if (pat === "rdl" || pat === "hip_hinge") {
      p1 = `
        ${articulatedFig({ head: [100, 42], neck: [100, 56], mid: [100, 78], hip: [98, 100], knee: [100, 132], foot: [98, 162], elbow: [104, 80], hand: [106, 104] })}
        ${barbellEnd(106, 106, 6.5)}
        ${guide(98, 44, 98, 164)}
        ${arrow(82, 100, 56, 100)}
      `;
      p2 = `
        ${articulatedFig({ head: [344, 74], neck: [330, 80], mid: [304, 90], hip: [278, 100], knee: [298, 132], foot: [298, 162], elbow: [322, 108], hand: [314, 134] })}
        ${barbellEnd(314, 136, 6.5)}
        ${guide(274, 101, 336, 76)}
        ${guide(298, 126, 298, 164)}
        <text x="272" y="150" fill="var(--food)" font-size="9" font-weight="700">Vertical shin</text>
      `;
      cue1 = "1. Soft knees, push hips BACK";
      cue2 = "2. Vertical shin, bar shaves legs";
    } else if (pat === "walking_lunge" || pat === "lunge") {
      p1 = `
        ${articulatedFig({ head: [98, 44], neck: [98, 58], mid: [98, 80], hip: [98, 102], knee: [116, 130], foot: [124, 162], knee2: [80, 132], foot2: [70, 162], elbow: [98, 84], hand: [98, 110] })}
        ${dumbbellIcon(98, 112, false)}
        ${arrow(132, 92, 132, 124)}
      `;
      p2 = `
        ${articulatedFig({ head: [308, 68], neck: [308, 82], mid: [307, 102], hip: [306, 122], knee: [338, 124], foot: [340, 162], knee2: [286, 155], foot2: [256, 158], elbow: [306, 106], hand: [306, 132] })}
        ${dumbbellIcon(306, 134, false)}
        ${guide(308, 62, 308, 156)}
        ${guide(340, 122, 340, 164)}
        <text x="348" y="142" fill="var(--food)" font-size="9" font-weight="700">90°/90°</text>
      `;
      cue1 = "1. Long stride on train tracks";
      cue2 = "2. 90/90 drop, hover back knee";
    } else if (pat === "leg_curl" || pat === "knee_flexion") {
      const bench = (ox) => `
        <path d="M ${ox + 38},118 L ${ox + 96},114 L ${ox + 132},120" fill="none" stroke="var(--border)" stroke-width="9" stroke-linecap="round" stroke-linejoin="round" />
        <line x1="${ox + 56}" y1="120" x2="${ox + 56}" y2="164" stroke="var(--border)" stroke-width="4" />
        <line x1="${ox + 122}" y1="122" x2="${ox + 122}" y2="164" stroke="var(--border)" stroke-width="4" />
        <circle cx="${ox + 130}" cy="122" r="6" fill="var(--surface)" stroke="var(--iron)" stroke-width="2.5" />
      `;
      p1 = `
        ${bench(0)}
        ${articulatedFig({ head: [48, 103], neck: [62, 108], mid: [82, 107], hip: [102, 110], knee: [130, 118], foot: [168, 124], elbow: [56, 126], hand: [48, 136] })}
        <line x1="130" y1="122" x2="166" y2="122" stroke="var(--iron)" stroke-width="3" />
        <circle cx="166" cy="118" r="5" fill="var(--iron)" />
        ${curveArrow("M 172,114 Q 166,84 134,82")}
      `;
      p2 = `
        ${bench(210)}
        ${articulatedFig({ head: [258, 103], neck: [272, 108], mid: [292, 107], hip: [312, 110], knee: [340, 118], foot: [324, 84], elbow: [266, 126], hand: [258, 136] })}
        <line x1="340" y1="122" x2="324" y2="86" stroke="var(--iron)" stroke-width="3" />
        <circle cx="322" cy="84" r="5" fill="var(--iron)" />
        ${guide(270, 111, 338, 118)}
        <text x="292" y="96" fill="var(--food)" font-size="9" font-weight="700">Hips flat</text>
      `;
      cue1 = "1. Knee aligned to cam pivot";
      cue2 = "2. Curl heels to glutes, hips flat";
    } else if (pat === "calf_raise") {
      const step = (ox) => `
        <rect x="${ox + 72}" y="142" width="44" height="22" rx="3" fill="var(--border)" />
      `;
      p1 = `
        ${step(0)}
        ${articulatedFig({ head: [100, 34], neck: [100, 48], mid: [100, 70], hip: [100, 92], knee: [100, 120], foot: [100, 149], toe: [115, 142], elbow: [92, 66], hand: [98, 48] })}
        ${guide(70, 142, 144, 142)}
        ${arrow(134, 132, 134, 154)}
        <text x="140" y="156" fill="var(--iron)" font-size="9" font-weight="700">-20° (2s)</text>
      `;
      p2 = `
        ${step(210)}
        ${articulatedFig({ head: [310, 24], neck: [310, 38], mid: [310, 60], hip: [310, 82], knee: [310, 110], foot: [310, 130], toe: [325, 142], elbow: [302, 56], hand: [308, 38] })}
        ${guide(280, 142, 354, 142)}
        ${arrow(344, 146, 344, 120)}
        <text x="350" y="128" fill="var(--food)" font-size="9" font-weight="700">+35° peak</text>
      `;
      cue1 = "1. Drop heels -20° (2s pause)";
      cue2 = "2. Drive high +35° onto tiptoes";
    } else if (pat === "plank") {
      p1 = `
        ${articulatedFig({ head: [54, 114], neck: [70, 118], mid: [98, 130], hip: [124, 142], knee: [152, 148], foot: [176, 158], elbow: [68, 152], hand: [50, 156], torsoColor: "var(--amber)" })}
        <line x1="52" y1="112" x2="180" y2="156" stroke="var(--amber)" stroke-width="1.7" stroke-dasharray="4 3" />
        <text x="122" y="106" text-anchor="middle" fill="var(--amber)" font-size="10" font-weight="700">✕ Avoid lumbar sag</text>
      `;
      p2 = `
        ${articulatedFig({ head: [264, 114], neck: [280, 118], mid: [306, 125], hip: [332, 132], knee: [360, 144], foot: [386, 158], elbow: [278, 152], hand: [260, 156] })}
        ${guide(260, 112, 390, 157)}
        <text x="328" y="104" text-anchor="middle" fill="var(--food)" font-size="10" font-weight="700">✓ Straight hollow brace</text>
      `;
      cue1 = "1. Fault: sagging lower back";
      cue2 = "2. Tuck pelvis — rigid straight line";
    } else if (pat === "push_up") {
      p1 = `
        ${articulatedFig({ head: [58, 92], neck: [72, 100], mid: [98, 114], hip: [126, 128], knee: [152, 142], foot: [178, 158], elbow: [74, 130], hand: [74, 160] })}
        ${guide(56, 94, 180, 158)}
        ${arrow(102, 92, 102, 120)}
      `;
      p2 = `
        ${articulatedFig({ head: [264, 136], neck: [280, 140], mid: [306, 145], hip: [334, 150], knee: [360, 154], foot: [386, 159], elbow: [292, 126], hand: [284, 160] })}
        ${guide(260, 138, 390, 160)}
        ${arrow(310, 134, 310, 104)}
      `;
      cue1 = "1. Rigid floor plank, hands under chest";
      cue2 = "2. Lower in one piece, chest to floor";
    } else if (pat === "goblet_squat") {
      p1 = `
        ${articulatedFig({ head: [100, 42], neck: [100, 56], mid: [100, 78], hip: [98, 100], knee: [100, 132], foot: [98, 162], elbow: [106, 80], hand: [114, 68] })}
        ${dumbbellIcon(116, 68, false)}
        ${guide(98, 36, 98, 164)}
        ${arrow(132, 70, 132, 110)}
      `;
      p2 = `
        ${articulatedFig({ head: [312, 72], neck: [308, 86], mid: [300, 108], hip: [288, 132], knee: [326, 122], foot: [306, 162], elbow: [316, 112], hand: [320, 96] })}
        ${dumbbellIcon(322, 95, false)}
        ${guide(276, 122, 344, 122)}
        <text x="348" y="102" fill="var(--food)" font-size="9" font-weight="700">DB at</text>
        <text x="348" y="112" fill="var(--food)" font-size="9" font-weight="700">sternum</text>
      `;
      cue1 = "1. Cup DB vertically at sternum";
      cue2 = "2. Upright torso, elbows inside knees";
    } else if (pat === "posture_chin_tuck") {
      p1 = `
        ${articulatedFig({ head: [122, 54], headR: 12, neck: [96, 76], mid: [96, 104], hip: [96, 132], knee: [120, 138], foot: [122, 162], elbow: [100, 104], hand: [116, 118], torsoColor: "var(--amber)" })}
        ${guide(96, 36, 96, 148, "var(--amber)")}
        ${arrow(136, 54, 104, 54)}
        <text x="108" y="30" text-anchor="middle" fill="var(--amber)" font-size="10" font-weight="700">Forward head</text>
      `;
      p2 = `
        ${articulatedFig({ head: [306, 54], headR: 12, neck: [306, 76], mid: [306, 104], hip: [306, 132], knee: [330, 138], foot: [332, 162], elbow: [310, 104], hand: [326, 118] })}
        ${guide(306, 34, 306, 152)}
        <text x="310" y="30" text-anchor="middle" fill="var(--food)" font-size="10" font-weight="700">Ear stacked over shoulder</text>
      `;
      cue1 = "1. Glide chin straight BACK";
      cue2 = "2. Hold 5s — keep eyes level";
    } else if (pat === "posture_wall_angel") {
      const wall = (ox) => `
        <line x1="${ox + 76}" y1="22" x2="${ox + 76}" y2="164" stroke="var(--border)" stroke-width="6" />
        <circle cx="${ox + 82}" cy="46" r="2.5" fill="var(--food)" />
        <circle cx="${ox + 82}" cy="68" r="2.5" fill="var(--food)" />
        <circle cx="${ox + 82}" cy="98" r="2.5" fill="var(--food)" />
      `;
      p1 = `
        ${wall(0)}
        ${articulatedFig({ head: [90, 46], neck: [90, 60], mid: [90, 82], hip: [90, 104], knee: [104, 134], foot: [106, 162], elbow: [84, 78], hand: [84, 54] })}
        ${arrow(112, 78, 112, 42)}
        <text x="128" y="66" fill="var(--muted)" font-size="10" font-weight="700">W</text>
      `;
      p2 = `
        ${wall(210)}
        ${articulatedFig({ head: [300, 46], neck: [300, 60], mid: [300, 82], hip: [300, 104], knee: [314, 134], foot: [316, 162], elbow: [294, 46], hand: [294, 24] })}
        ${guide(292, 26, 292, 118)}
        <text x="336" y="42" fill="var(--food)" font-size="10" font-weight="700">Y reach</text>
      `;
      cue1 = "1. Head, upper & low back on wall";
      cue2 = "2. Slide W → Y keeping ribs down";
    } else if (pat === "posture_thoracic") {
      const desk = (ox) => `
        <rect x="${ox + 122}" y="106" width="56" height="8" rx="3" fill="var(--border)" />
        <line x1="${ox + 170}" y1="114" x2="${ox + 170}" y2="164" stroke="var(--border)" stroke-width="4" />
      `;
      p1 = `
        ${desk(0)}
        ${articulatedFig({ head: [110, 92], neck: [100, 98], mid: [83, 105], hip: [66, 112], knee: [66, 154], foot: [42, 160], elbow: [132, 102], hand: [150, 98] })}
        ${arrow(102, 104, 102, 130)}
      `;
      p2 = `
        ${desk(210)}
        ${articulatedFig({ head: [318, 116], neck: [310, 114], mid: [292, 114], hip: [274, 112], knee: [274, 154], foot: [250, 160], elbow: [342, 102], hand: [360, 96] })}
        ${guide(272, 112, 346, 102)}
        <text x="310" y="140" text-anchor="middle" fill="var(--food)" font-size="9.5" font-weight="700">Open T-spine on exhale</text>
      `;
      cue1 = "1. Elbows on desk, hips back";
      cue2 = "2. Melt chest down, abs braced";
    } else if (pat === "posture_hip_flexor") {
      p1 = `
        ${articulatedFig({ head: [98, 52], neck: [98, 66], mid: [98, 88], hip: [98, 112], knee: [130, 118], foot: [132, 160], knee2: [96, 156], foot2: [68, 160], elbow: [98, 90], hand: [104, 110] })}
        ${curveArrow("M 84,104 Q 82,118 94,122")}
        ${arrow(110, 108, 132, 108)}
        <text x="64" y="96" fill="var(--food)" font-size="8.8" font-weight="700">Tuck pelvis</text>
      `;
      p2 = `
        ${articulatedFig({ head: [316, 52], neck: [316, 66], mid: [316, 88], hip: [316, 112], knee: [346, 118], foot: [348, 160], knee2: [296, 156], foot2: [268, 160], elbow: [316, 44], hand: [316, 24] })}
        ${guide(316, 42, 316, 132)}
        <circle cx="312" cy="124" r="6" fill="var(--iron)" opacity="0.28" />
        <text x="348" y="90" fill="var(--food)" font-size="8.8" font-weight="700">Glute</text>
        <text x="348" y="100" fill="var(--food)" font-size="8.8" font-weight="700">tight</text>
      `;
      cue1 = "1. Squeeze back glute + tuck pelvis";
      cue2 = "2. Shift forward 4cm, stay tall";
    } else {
      p1 = `
        ${articulatedFig({ head: [100, 44], neck: [100, 58], mid: [100, 80], hip: [100, 104], knee: [100, 134], foot: [100, 162], elbow: [102, 84], hand: [104, 108] })}
        ${guide(100, 34, 100, 164)}
        ${arrow(120, 106, 120, 72)}
      `;
      p2 = `
        ${articulatedFig({ head: [310, 44], neck: [310, 58], mid: [310, 80], hip: [310, 104], knee: [310, 134], foot: [310, 162], elbow: [312, 84], hand: [326, 62] })}
        ${guide(310, 34, 310, 164)}
        ${arrow(334, 68, 334, 102)}
      `;
      cue1 = "1. Tall posture, steady joints";
      cue2 = "2. Controlled peak, slow lower";
    }

    return `
      <div class="diagram-card">
        <div class="diagram-title">Biomechanical Path &amp; Joint Angles${title ? ` — ${esc(title)}` : ""}</div>
        <svg viewBox="0 0 420 192" class="movement-svg" role="img" aria-label="Start and finish biomechanical posture diagram">
          <defs>
            <marker id="${markerId}" markerWidth="7" markerHeight="7" refX="5" refY="3.5" orient="auto">
              <polygon points="0 0, 7 3.5, 0 7" fill="var(--food)" />
            </marker>
            <marker id="${warnMarkerId}" markerWidth="7" markerHeight="7" refX="5" refY="3.5" orient="auto">
              <polygon points="0 0, 7 3.5, 0 7" fill="var(--amber)" />
            </marker>
          </defs>
          <line x1="16" y1="164" x2="196" y2="164" stroke="var(--border)" stroke-width="1.5" />
          <line x1="224" y1="164" x2="404" y2="164" stroke="var(--border)" stroke-width="1.5" />
          <line x1="210" y1="16" x2="210" y2="174" stroke="var(--border)" stroke-dasharray="4 4" />
          ${p1}
          ${p2}
          <text x="106" y="183" text-anchor="middle" fill="var(--muted)" font-size="10.2" font-weight="600">${cue1}</text>
          <text x="314" y="183" text-anchor="middle" fill="var(--food)" font-size="10.2" font-weight="700">${cue2}</text>
        </svg>
      </div>
    `;
  }

  /* ================= 4. MEAL VISUAL ================= */
  function renderMealVisualSVG(recipe) {
    const prep = Math.max(1, Number(recipe.prep_min || 5));
    const cook = Math.max(1, Number(recipe.cook_min || 10));
    const total = prep + cook;
    const prepPct = Math.round((prep / total) * 100);
    const cookPct = 100 - prepPct;

    const ings = recipe.ingredients || [];
    let proteinCnt = 0;
    let produceCnt = 0;
    let baseCnt = 0;
    ings.forEach((i) => {
      const a = (i.aisle || "").toLowerCase();
      if (a.includes("meat") || a.includes("dairy") || /egg|tofu|tuna|bean/i.test(i.name || "")) proteinCnt++;
      else if (a.includes("produce") || a.includes("frozen")) produceCnt++;
      else baseCnt++;
    });
    const sum = Math.max(1, proteinCnt + produceCnt + baseCnt);
    const pW = Math.round((proteinCnt / sum) * 320);
    const vW = Math.round((produceCnt / sum) * 320);
    const bW = Math.max(20, 320 - pW - vW);

    return `
      <div class="diagram-card">
        <div class="diagram-title">Prep &amp; Cook Flow (${total} min total)</div>
        <svg viewBox="0 0 360 88" role="img" aria-label="Prep and cook flow (${total} min total) and plate balance: ${proteinCnt} protein, ${produceCnt} produce, ${baseCnt} carbs and flavor" style="width:100%;height:auto;display:block;">
          <text x="20" y="16" fill="var(--muted)" font-size="10.5" font-weight="600">PREP ${prep}m (${prepPct}%)</text>
          <text x="340" y="16" text-anchor="end" fill="var(--muted)" font-size="10.5" font-weight="600">COOK ${cook}m (${cookPct}%)</text>
          <rect x="20" y="22" width="${Math.max(24, Math.round(320 * (prepPct / 100)))}" height="12" rx="6" fill="var(--amber)" />
          <rect x="${20 + Math.max(24, Math.round(320 * (prepPct / 100))) + 4}" y="22" width="${Math.max(24, 316 - Math.max(24, Math.round(320 * (prepPct / 100))))}" height="12" rx="6" fill="var(--food)" />

          <text x="20" y="54" fill="var(--muted)" font-size="10.5" font-weight="600">PLATE BALANCE</text>
          <rect x="20" y="60" width="${Math.max(16, pW)}" height="12" rx="4" fill="var(--iron)" />
          <rect x="${20 + Math.max(16, pW) + 2}" y="60" width="${Math.max(16, vW)}" height="12" rx="4" fill="var(--food)" />
          <rect x="${20 + Math.max(16, pW) + Math.max(16, vW) + 4}" y="60" width="${Math.max(16, bW)}" height="12" rx="4" fill="var(--amber)" />
          <text x="20" y="84" fill="var(--iron)" font-size="9.5" font-weight="700">● Protein (${proteinCnt})</text>
          <text x="125" y="84" fill="var(--food)" font-size="9.5" font-weight="700">● Produce (${produceCnt})</text>
          <text x="235" y="84" fill="var(--amber)" font-size="9.5" font-weight="700">● Carbs &amp; Flavor (${baseCnt})</text>
        </svg>
      </div>
    `;
  }

  window.Diagrams = {
    WGER_NAMES,
    WGER_FRONT_IDS,
    WGER_BACK_IDS,
    MOVEMENT_PATTERNS,
    isSafeCustomMedia,
    renderMuscleMapSVG,
    renderMovementSVG,
    renderRealDemoHTML,
    wireDemoAnimators,
    stopDemoAnimators,
    renderMealVisualSVG,
  };
})();
