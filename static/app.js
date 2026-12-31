(() => {
  "use strict";

  const DRAFT_STORAGE_KEY = "dfi_live_workout_draft_v2";
  const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const PERISHABLE_AISLES = new Set(["Meat & Seafood", "Produce", "Dairy & Eggs", "Bakery"]);
  const MAX_MEDIA_BYTES = 5 * 1024 * 1024;
  const ALLOWED_MEDIA_EXTS = [".jpg", ".jpeg", ".png", ".webp", ".gif"];
  const EQUIPMENT_OPTIONS = ["Barbell", "Dumbbell", "Cable", "Machine", "Bodyweight", "Kettlebell", "Band"];
  const METRIC_LABELS = {
    weight_reps: "Weight × Reps",
    weighted_bw: "Bodyweight (+ Optional Load) × Reps",
    timed_sec: "Timed Hold (Seconds)",
    per_side_sec: "Timed Hold — Per Side (Seconds)",
  };
  const LOAD_MODE_LABELS = {
    barbell_20kg: "20kg Barbell — log total weight",
    per_dumbbell: "Per Dumbbell — log 1 DB (×2 volume)",
    single_dumbbell: "Single Dumbbell / Goblet",
    cable_stack: "Cable Stack",
    machine_stack: "Machine Stack",
    bodyweight: "Bodyweight (add kg if weighted)",
  };

  let sharedAudioCtx = null;
  let _modalPrevFocus = null;
  let _modalOnCloseReturn = null;
  let _workoutPrevFocus = null;

  function localTodayISO() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function bindActivateKey(el, fn) {
    if (!el) return;
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fn(e);
      }
    });
  }

  const state = {
    view: "today",
    gymTab: "routines", // routines | atlas
    atlasGroup: "All",
    dashboard: null,
    recipes: [],
    matches: null,
    fridgeInput: "",
    effortFilter: "all",
    recipeSearch: "",
    weekStart: null,
    currentPlanEntries: [],
    grocery: null,
    pantry: [],
    exercises: [],
    templates: [],
    sessions: [],
    expandedSessions: new Set(),
    editingSessionId: null,
    progressList: [],
    selectedExerciseId: null,
    settings: {
      unit: "kg",
      theme: "light",
      training_days: [0, 1, 3, 4],
      default_servings: 2,
      hide_pantry_in_grocery: true,
      show_macros: false,
      water_glasses: 0,
      posture_resets_today: 0,
    },
    aisles: [],
    liveWorkout: null,
    elapsedTimerId: null,
    restTimerId: null,
    restEndTime: 0,
    cookTimerId: null,
    cookEndTime: 0,
    postureTimerId: null,
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 2900);
  }

  function runSafe(fn) {
    return async (...args) => {
      try {
        return await fn(...args);
      } catch (err) {
        console.error(err);
        toast(err?.message || "Something went wrong");
      }
    };
  }

  async function withButtonLock(btn, asyncFn) {
    if (btn && btn.dataset.locked === "1") return;
    if (btn) {
      btn.dataset.locked = "1";
      btn.disabled = true;
      btn.classList.add("is-loading");
    }
    try {
      return await asyncFn();
    } finally {
      if (btn) {
        delete btn.dataset.locked;
        btn.disabled = false;
        btn.classList.remove("is-loading");
      }
    }
  }

  function estimateE1RMClient(weight, reps) {
    const w = Number(weight || 0);
    const r = Number(reps || 0);
    if (w <= 0 || r <= 0) return 0;
    if (r === 1) return Math.round(w * 10) / 10;
    return Math.round(w * (1 + r / 30) * 10) / 10;
  }

  function stopCookTimer() {
    if (state.cookTimerId !== null) {
      clearInterval(state.cookTimerId);
      state.cookTimerId = null;
    }
    state.cookEndTime = 0;
  }

  function isCookTimerRunning() {
    return state.cookTimerId !== null && state.cookEndTime > Date.now();
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function effortBadge(effort) {
    if (effort === "lazy") return `<span class="badge food">Lazy ≤20m</span>`;
    if (effort === "weekend") return `<span class="badge amber">Weekend</span>`;
    return `<span class="badge">Normal</span>`;
  }

  function formatMacrosText(obj) {
    if (!state.settings?.show_macros || !obj) return "";
    const parts = [];
    if (obj.kcal != null && Number(obj.kcal) > 0) parts.push(`~${Math.round(Number(obj.kcal))} kcal`);
    if (obj.protein_g != null && Number(obj.protein_g) > 0) parts.push(`${Math.round(Number(obj.protein_g))}g P`);
    if (obj.carbs_g != null && Number(obj.carbs_g) >= 0) parts.push(`${Math.round(Number(obj.carbs_g))}g C`);
    if (obj.fat_g != null && Number(obj.fat_g) >= 0) parts.push(`${Math.round(Number(obj.fat_g))}g F`);
    return parts.join(" · ");
  }

  function formatMacrosPill(obj, label = "") {
    const txt = formatMacrosText(obj);
    if (!txt) return "";
    return `<span class="macro-pill">${label ? `${esc(label)}: ` : ""}${esc(txt)}</span>`;
  }

  function openPerishableCheckModal({ planId, recipe, onDone }) {
    const ings = (recipe?.ingredients || []).filter((i) => !i.optional && String(i.name || "").trim());
    const rowsHtml = ings.length
      ? ings.map((i, idx) => {
          const aisle = i.aisle || guessAisleClient(i.name || "");
          const isPerishable = PERISHABLE_AISLES.has(aisle);
          return `
            <label class="perishable-item">
              <div class="row" style="gap:9px;min-width:0;">
                <input type="checkbox" class="pc-check" data-name="${esc(i.name)}" ${isPerishable ? "checked" : ""} />
                <span style="font-size:13.5px;font-weight:500;">${esc(i.name)}</span>
              </div>
              <span class="badge ${isPerishable ? "amber" : ""}">${esc(aisle)}</span>
            </label>
          `;
        }).join("")
      : `<div class="subtitle">No non-optional ingredients listed for this recipe.</div>`;

    const body = `
      <div class="stack">
        <p class="subtitle" style="margin:0;">
          <strong>${esc(recipe?.title || "This meal")}</strong> is ready! Check any ingredients you <strong>used up / ran out of</strong> so they're marked out of stock in your Pantry for next time.
        </p>
        <div class="perishable-list">${rowsHtml}</div>
      </div>
    `;
    const footer = `
      <button type="button" class="ghost-btn" id="pcCancel">Cancel</button>
      <div class="btn-row">
        <button type="button" class="ghost-btn" id="pcSkip">Just Mark Cooked</button>
        <button type="button" class="primary-btn" id="pcConfirm">Mark Cooked &amp; Update Pantry</button>
      </div>
    `;
    openModal("Perishable Check — Pantry Decay", body, footer);

    const submit = async (usedOut) => {
      await api(`/api/plan/${planId}/mark-cooked`, {
        method: "POST",
        body: JSON.stringify({ cooked: true, used_out_of_stock: usedOut }),
      });
      await refreshCore();
      closeModal();
      toast(
        usedOut.length
          ? `Marked cooked ✓ · ${usedOut.length} item${usedOut.length === 1 ? "" : "s"} marked out of stock`
          : "Marked cooked ✓"
      );
      if (onDone) await onDone();
    };

    document.getElementById("pcCancel").onclick = closeModal;
    document.getElementById("pcSkip").onclick = runSafe(() => submit([]));
    document.getElementById("pcConfirm").onclick = runSafe(() => {
      const selected = Array.from(document.querySelectorAll(".pc-check"))
        .filter((cb) => cb.checked)
        .map((cb) => cb.dataset.name);
      return submit(selected);
    });
  }

  function formatWeight(kg) {
    const val = Number(kg || 0);
    if (val === 0) return "BW";
    return `${val % 1 === 0 ? val.toFixed(0) : val.toFixed(1)} kg`;
  }

  function formatNum(v) {
    const n = Number(v || 0);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (Math.abs(n - Math.round(n)) < 0.01) return String(Math.round(n));
    return String(Number(n.toFixed(2)));
  }

  function parseFraction(raw) {
    const s = String(raw ?? "").trim();
    if (!s) return 0;
    // Mixed fraction e.g. "1 1/2"
    const mixed = s.match(/^(\d+)\s+(\d+)\s*\/\s*(\d+)$/);
    if (mixed) {
      const den = Number(mixed[3]);
      return den ? Number(mixed[1]) + Number(mixed[2]) / den : 0;
    }
    // Simple fraction e.g. "1/2" or "3/4"
    const frac = s.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
    if (frac) {
      const den = Number(frac[2]);
      return den ? Number(frac[1]) / den : 0;
    }
    const num = Number(s);
    return Number.isFinite(num) && num >= 0 ? num : 0;
  }

  function guessAisleClient(name) {
    const low = (name || "").toLowerCase();
    if (!low.trim()) return "Produce";
    if (/(sauce|oil|powder|paste|vinegar|seasoning|flakes|dried |ground cumin|black pepper|stock|broth)/.test(low)) {
      return "Spices & Sauces";
    }
    if (/(canned|tinned|\btin )/.test(low)) return "Pantry & Dry Goods";
    if (low.includes("frozen")) return "Frozen";
    const rules = [
      ["Meat & Seafood", /(chicken|beef|pork|lamb|turkey|salmon|tuna|shrimp|prawn|fish|bacon|sausage|steak|mince|tofu|tempeh)/],
      ["Dairy & Eggs", /(milk|cheese|butter|yogurt|yoghurt|cream|\begg|parmesan|mozzarella|feta|cheddar|halloumi)/],
      ["Produce", /(onion|garlic|ginger|tomato|potato|carrot|broccoli|spinach|lettuce|cucumber|pepper|capsicum|zucchini|courgette|mushroom|avocado|lemon|lime|banana|apple|berr|cilantro|coriander|parsley|basil|chili|chilli|jalapeno|cabbage|bok choy|green bean|asparagus|corn|celery|scallion|herb|edamame)/],
      ["Bakery", /(bread|sourdough|bun|roll|tortilla|wrap|pita|naan|bagel|muffin)/],
      ["Frozen", /(ice cream|dumpling|gyoza)/],
      ["Spices & Sauces", /(sriracha|honey|maple|salt|paprika|cumin|oregano|thyme|garam masala|cinnamon|mustard|mayo|ketchup|pesto|salsa|miso|gochujang|tahini|peanut butter|bbq|teriyaki)/],
      ["Pantry & Dry Goods", /(rice|pasta|spaghetti|penne|noodle|ramen|udon|oats|flour|sugar|bean|chickpea|lentil|coconut milk|quinoa|couscous|breadcrumb|panko|nut|almond|walnut|cashew|seed|sesame|chia|protein|whey|granola|cracker|cereal|passata)/],
      ["Drinks & Snacks", /(coffee|tea|juice|sparkling|soda|water|chip|chocolate|popcorn|\bbar\b)/],
      ["Household", /(paper towel|toilet paper|dish soap|sponge|foil|laundry|bin bag|trash bag|toothpaste|shampoo|detergent)/],
    ];
    for (const [aisle, re] of rules) {
      if (re.test(low)) return aisle;
    }
    return "Other";
  }

  function shiftWeek(dateStr, deltaDays) {
    const d = new Date(dateStr + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + deltaDays);
    return d.toISOString().slice(0, 10);
  }

  function playBeep(pulses = 3) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!sharedAudioCtx) sharedAudioCtx = new AC();
      if (sharedAudioCtx.state === "suspended") sharedAudioCtx.resume();
      const base = sharedAudioCtx.currentTime;
      for (let i = 0; i < pulses; i++) {
        const osc = sharedAudioCtx.createOscillator();
        const gain = sharedAudioCtx.createGain();
        osc.connect(gain);
        gain.connect(sharedAudioCtx.destination);
        osc.frequency.value = i === pulses - 1 ? 880 : 660;
        gain.gain.value = 0.09;
        const start = base + i * 0.22;
        osc.start(start);
        osc.stop(start + 0.14);
      }
    } catch (_) {}
  }

  let _wakeLock = null;
  async function requestWakeLock() {
    try {
      if ("wakeLock" in navigator && !_wakeLock) {
        _wakeLock = await navigator.wakeLock.request("screen");
        _wakeLock.addEventListener("release", () => { _wakeLock = null; });
      }
    } catch (_) {}
  }
  function releaseWakeLock() {
    try {
      if (_wakeLock) { _wakeLock.release().catch(() => {}); _wakeLock = null; }
    } catch (_) {}
  }
  const _BASE_TITLE = document.title;

  function calculateWarmupSetsClient(workingWeightKg, loadMode = "barbell_20kg") {
    const working = Number(workingWeightKg || 0);
    if (working <= 0) return [];
    const bar = loadMode === "barbell_20kg" ? 20 : 0;
    const roundStep = (v, step = 2.5) => Math.round(v / step) * step;
    if (bar > 0) {
      if (working < 35) {
        return working > bar ? [{ weight_kg: bar, reps: 8, label: "Empty bar" }] : [];
      }
      const ramp = [{ weight_kg: bar, reps: 10, label: "Empty bar" }];
      let prev = bar;
      for (const [frac, reps, label] of [[0.5, 5, "50%"], [0.72, 3, "72%"], [0.86, 1, "86%"]]) {
        const w = Math.max(bar, roundStep(working * frac, 2.5));
        if (w > prev && w < working) {
          ramp.push({ weight_kg: w, reps, label });
          prev = w;
        }
      }
      return ramp;
    }
    if (working < 10) return [];
    const step = working < 25 ? 1 : 2.5;
    const ramp = [];
    let prev = 0;
    for (const [frac, reps, label] of [[0.5, 8, "50%"], [0.75, 3, "75%"]]) {
      const w = Math.max(step, roundStep(working * frac, step));
      if (w > prev && w < working) {
        ramp.push({ weight_kg: w, reps, label });
        prev = w;
      }
    }
    return ramp;
  }

  function calculateBarbellPlatesClient(totalWeightKg, barWeightKg = 20) {
    const total = Number(totalWeightKg || 0);
    if (total <= barWeightKg) {
      return { total, bar: barWeightKg, plates: [], perSide: 0, achieved: barWeightKg, remainder: 0 };
    }
    let rem = Math.round(((total - barWeightKg) / 2) * 10000) / 10000;
    const plates = [];
    for (const p of [25, 20, 15, 10, 5, 2.5, 1.25]) {
      while (rem + 1e-6 >= p) {
        plates.push(p);
        rem = Math.round((rem - p) * 10000) / 10000;
      }
    }
    const perSide = Math.round(plates.reduce((a, b) => a + b, 0) * 100) / 100;
    const achieved = Math.round((barWeightKg + 2 * perSide) * 100) / 100;
    return { total, bar: barWeightKg, plates, perSide, achieved, remainder: Math.max(0, Math.round((total - achieved) * 100) / 100) };
  }

  function describeLoadMode(ex) {
    const parts = [];
    if (ex.metric_type === "timed_sec") parts.push("Timed Hold — log seconds");
    else if (ex.metric_type === "per_side_sec") parts.push("Timed Hold — seconds per side");
    else parts.push(LOAD_MODE_LABELS[ex.load_mode] || ex.load_mode || "Standard");
    if (ex.is_unilateral && ex.metric_type !== "per_side_sec") parts.push("Unilateral (per side)");
    return parts.join(" · ");
  }

  function openModal(title, bodyHtml, footerHtml = "", wide = false, opts = {}) {
    const modalEl = document.getElementById("appModal");
    const wasHidden = modalEl.classList.contains("hidden");
    if (wasHidden && document.activeElement instanceof HTMLElement) {
      _modalPrevFocus = document.activeElement;
    }
    _modalOnCloseReturn = typeof opts.onCloseReturn === "function" ? opts.onCloseReturn : null;
    window.Diagrams.stopDemoAnimators();
    stopCookTimer();
    clearInterval(state.postureTimerId);
    document.getElementById("appModalTitle").textContent = title;
    const bodyEl = document.getElementById("appModalBody");
    bodyEl.innerHTML = bodyHtml;
    bodyEl.scrollTop = 0;
    document.getElementById("appModalFooter").innerHTML = footerHtml;
    document.getElementById("appModalBox").classList.toggle("modal-wide", wide);
    modalEl.classList.remove("hidden");
    window.Diagrams.wireDemoAnimators(bodyEl);
  }

  function closeModal(force = false, opts = {}) {
    if (!force && isCookTimerRunning()) {
      if (!confirm("A kitchen timer is still running. Close Cook Mode and stop the timer?")) {
        return false;
      }
    }
    const onReturn = !opts.skipReturn ? _modalOnCloseReturn : null;
    _modalOnCloseReturn = null;
    window.Diagrams.stopDemoAnimators();
    stopCookTimer();
    clearInterval(state.postureTimerId);
    releaseWakeLock();
    if (onReturn) {
      onReturn();
      return true;
    }
    document.getElementById("appModal").classList.add("hidden");
    if (_modalPrevFocus && document.body.contains(_modalPrevFocus)) {
      try { _modalPrevFocus.focus(); } catch (_) {}
    }
    _modalPrevFocus = null;
    return true;
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme === "dark" ? "dark" : "light");
    state.settings.theme = theme;
  }

  /* ================= LIVE WORKOUT DRAFT PERSISTENCE ================= */
  function saveWorkoutDraft() {
    try {
      if (state.liveWorkout) {
        const notesEl = document.getElementById("lwNotes");
        if (notesEl && !document.getElementById("workoutModal").classList.contains("hidden")) {
          state.liveWorkout.notes = notesEl.value;
        }
        localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(state.liveWorkout));
      } else {
        localStorage.removeItem(DRAFT_STORAGE_KEY);
      }
    } catch (_) {}
  }

  function loadWorkoutDraft() {
    try {
      const raw = localStorage.getItem(DRAFT_STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.exercises) && parsed.started_at) {
        return parsed;
      }
    } catch (_) {}
    return null;
  }

  function clearWorkoutDraft() {
    state.liveWorkout = null;
    try { localStorage.removeItem(DRAFT_STORAGE_KEY); } catch (_) {}
    stopElapsedClock();
    stopRestTimer();
  }

  function renderResumeBannerHTML() {
    const lw = state.liveWorkout;
    if (!lw || !document.getElementById("workoutModal").classList.contains("hidden")) return "";
    const doneSets = lw.exercises.reduce((acc, ex) => acc + ex.sets.filter((s) => s.done).length, 0);
    const totalSets = lw.exercises.reduce((acc, ex) => acc + ex.sets.length, 0);
    const mins = Math.max(1, Math.floor((Date.now() - lw.started_at) / 60000));
    return `
      <div class="resume-banner">
        <div>
          <span class="badge iron">Active Session Draft</span>
          <strong style="margin-left:8px;">${esc(lw.name)}</strong>
          <div class="subtitle">${doneSets}/${totalSets} sets checked · started ${mins}m ago</div>
        </div>
        <div class="btn-row">
          <button class="ghost-btn" data-discard-draft="1">Discard</button>
          <button class="primary-btn iron" data-resume-draft="1">Resume Active Workout</button>
        </div>
      </div>
    `;
  }

  function wireResumeBanner(rootEl) {
    const resBtn = rootEl.querySelector("[data-resume-draft]");
    if (resBtn) resBtn.onclick = resumeLiveWorkout;
    const discBtn = rootEl.querySelector("[data-discard-draft]");
    if (discBtn) {
      discBtn.onclick = () => {
        if (!confirm("Discard your unfinished workout draft?")) return;
        clearWorkoutDraft();
        toast("Workout draft discarded");
        renderActiveView();
      };
    }
  }

  async function ensureExercisesLoaded(force = false) {
    if (force || !state.exercises.length) {
      state.exercises = (await api("/api/exercises")).exercises;
    }
    return state.exercises;
  }

  async function refreshFridgeMatchesIfActive() {
    if (state.fridgeInput && state.fridgeInput.trim()) {
      const res = await api("/api/recipes/match", {
        method: "POST",
        body: JSON.stringify({ have_items: state.fridgeInput, include_pantry: true }),
      });
      state.matches = res.matches;
    } else {
      state.matches = null;
    }
  }

  function closeMobileSidebar() {
    const sb = document.getElementById("sidebar");
    const scrim = document.getElementById("sidebarScrim");
    const btn = document.getElementById("mobileNavBtn");
    if (sb) sb.classList.remove("open");
    if (scrim) scrim.classList.add("hidden");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  async function switchView(view) {
    state.view = view;
    document.querySelectorAll(".nav-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });
    document.querySelectorAll(".view").forEach((s) => {
      s.classList.toggle("active", s.id === `view-${view}`);
    });
    closeMobileSidebar();
    await renderActiveView();
  }

  async function refreshCore(opts = {}) {
    const qs = (!opts.forceCurrentWeek && state.weekStart) ? `?week_start=${encodeURIComponent(state.weekStart)}` : "";
    const [dash, aislesRes] = await Promise.all([
      api(`/api/dashboard${qs}`),
      state.aisles.length ? Promise.resolve({ aisles: state.aisles }) : api("/api/aisles"),
    ]);
    state.dashboard = dash;
    state.settings = dash.settings;
    state.aisles = aislesRes.aisles;
    if (!state.weekStart) state.weekStart = dash.week_start;
    applyTheme(state.settings.theme || "light");
    document.getElementById("groceryBadge").textContent = dash.grocery_remaining;
  }

  async function renderActiveView() {
    try {
      const titleEl = document.getElementById("pageTitle");
      const subEl = document.getElementById("pageSubtitle");
      const actionsEl = document.getElementById("topbarActions");
      actionsEl.innerHTML = "";

      if (state.view === "today") {
        await refreshCore({ forceCurrentWeek: true });
        titleEl.textContent = "Today";
        subEl.textContent = `${state.dashboard.today} · Week of ${state.dashboard.week_start}`;
        actionsEl.innerHTML = `
          <button class="ghost-btn" id="topFridgeBtn">What can I cook?</button>
          <button class="primary-btn iron" id="topQuickGymBtn">${state.liveWorkout ? "Resume Workout" : "Start Workout"}</button>
        `;
        document.getElementById("topFridgeBtn").onclick = () => switchView("recipes");
        document.getElementById("topQuickGymBtn").onclick = runSafe(async () => {
          if (state.liveWorkout) resumeLiveWorkout();
          else if (state.dashboard.next_template) await startLiveWorkout(state.dashboard.next_template.id);
          else await switchView("gym");
        });
        renderToday();
      } else if (state.view === "recipes") {
        const [recRes, pantryRes] = await Promise.all([api("/api/recipes"), api("/api/pantry")]);
        state.recipes = recRes.recipes;
        state.pantry = pantryRes.items;
        titleEl.textContent = "Dinners & Fridge Matcher";
        subEl.textContent = `${state.recipes.length} saved meals · filter by what's already in your fridge`;
        actionsEl.innerHTML = `<button class="primary-btn" id="newRecipeBtn">+ New Recipe</button>`;
        document.getElementById("newRecipeBtn").onclick = () => openRecipeEditor(null);
        renderRecipes();
      } else if (state.view === "planner") {
        const [planRes, recRes] = await Promise.all([
          api(`/api/plan?week_start=${encodeURIComponent(state.weekStart)}`),
          api("/api/recipes"),
        ]);
        state.recipes = recRes.recipes;
        state.currentPlanEntries = planRes.entries || [];
        titleEl.textContent = "Week Plan";
        subEl.textContent = `${planRes.week_start} → ${planRes.week_end}`;
        actionsEl.innerHTML = `
          <button class="ghost-btn" id="prevWeekBtn">← Prev</button>
          <button class="ghost-btn" id="nextWeekBtn">Next →</button>
          <button class="primary-btn" id="autofillBtn">Auto-Fill Week</button>
        `;
        document.getElementById("prevWeekBtn").onclick = () => {
          state.weekStart = shiftWeek(state.weekStart, -7);
          renderActiveView();
        };
        document.getElementById("nextWeekBtn").onclick = () => {
          state.weekStart = shiftWeek(state.weekStart, 7);
          renderActiveView();
        };
        document.getElementById("autofillBtn").onclick = runSafe((e) =>
          withButtonLock(e.currentTarget, async () => {
            if (state.currentPlanEntries.length > 0) {
              if (!confirm(`You already have ${state.currentPlanEntries.length} meal(s) planned this week. Replace them with an auto-filled plan?`)) {
                return;
              }
            }
            await api("/api/plan/autofill", {
              method: "POST",
              body: JSON.stringify({ week_start: state.weekStart, prefer_high_protein: true, easy_weekdays: true }),
            });
            toast("Week filled around your gym days");
            await refreshCore();
            await renderActiveView();
          })
        );
        renderPlanner(planRes);
      } else if (state.view === "grocery") {
        state.grocery = await api(`/api/grocery?week_start=${encodeURIComponent(state.weekStart)}`);
        document.getElementById("groceryBadge").textContent = state.grocery.remaining_count;
        titleEl.textContent = "Grocery List";
        subEl.textContent = `${state.grocery.remaining_count} remaining · merged from week of ${state.grocery.week_start}`;
        actionsEl.innerHTML = `
          <button class="ghost-btn" id="copyListBtn">Copy List</button>
          <button class="ghost-btn" id="restockCheckedBtn">Restock Checked → Pantry</button>
          <button class="ghost-btn" id="clearCheckedBtn">Clear Checked</button>
        `;
        document.getElementById("copyListBtn").onclick = copyGroceryText;
        document.getElementById("restockCheckedBtn").onclick = runSafe((e) =>
          withButtonLock(e.currentTarget, async () => {
            const res = await api("/api/grocery/restock-checked", {
              method: "POST",
              body: JSON.stringify({ week_start: state.weekStart }),
            });
            toast(`Restocked ${res.restocked} item(s) to Pantry & cleared checked`);
            await refreshCore();
            await renderActiveView();
          })
        );
        document.getElementById("clearCheckedBtn").onclick = runSafe((e) =>
          withButtonLock(e.currentTarget, async () => {
            await api("/api/grocery/clear-checked", {
              method: "POST",
              body: JSON.stringify({ week_start: state.weekStart }),
            });
            toast("Cleared checked items for this week");
            await renderActiveView();
          })
        );
        renderGrocery();
      } else if (state.view === "gym") {
        const [tplRes, exRes] = await Promise.all([api("/api/workouts/templates"), api("/api/exercises")]);
        state.templates = tplRes.templates;
        state.exercises = exRes.exercises;
        titleEl.textContent = "Gym, Posture & Form Atlas";
        subEl.textContent = "Real 2-frame form demos, Wger medical anatomy maps, tempo specs & RPE-aware kg targets.";
        actionsEl.innerHTML = `
          <button class="ghost-btn" id="newExBtn">+ Exercise</button>
          <button class="primary-btn iron" id="newTplBtn">+ Routine</button>
        `;
        document.getElementById("newExBtn").onclick = () => openExerciseEditor(null);
        document.getElementById("newTplBtn").onclick = () => openTemplateEditor(null, false);
        renderGym();
      } else if (state.view === "progress") {
        const [sessRes, progRes] = await Promise.all([api("/api/workouts/sessions"), api("/api/workouts/progress")]);
        state.sessions = sessRes.sessions;
        state.progressList = progRes.exercises;
        state.deloadSignals = progRes.deload_signals || [];
        if (!state.selectedExerciseId && state.progressList.length) {
          state.selectedExerciseId = state.progressList[0].id;
        }
        titleEl.textContent = "Progress & History";
        subEl.textContent = `${state.sessions.length} logged sessions · click any session to inspect or edit sets`;
        await renderProgress();
      } else if (state.view === "settings") {
        await refreshCore();
        state.pantry = (await api("/api/pantry")).items;
        titleEl.textContent = "Pantry & Settings";
        subEl.textContent = "Staples marked In Stock are automatically hidden from your grocery list.";
        renderSettings();
      }
    } catch (err) {
      console.error(err);
      toast(err?.message || "Failed to load view");
    }
  }

  /* ================= TODAY VIEW ================= */
  function renderToday() {
    const d = state.dashboard;
    const container = document.getElementById("view-today");
    const dinner = d.today_dinner;
    const nextTpl = d.next_template;
    const hideBanner = localStorage.getItem("dfi_hide_onboarding") === "1";
    const water = Number(state.settings.water_glasses || 0);
    const postureCount = Number(state.settings.posture_resets_today || 0);

    container.innerHTML = `
      ${renderResumeBannerHTML()}
      ${!hideBanner ? `
        <div class="guide-banner">
          <div class="row-between">
            <strong>Start Here — How This System Works in 3 Easy Clicks</strong>
            <button class="chip-btn" id="dismissGuideBtn">Hide guide</button>
          </div>
          <div class="guide-steps">
            <button type="button" class="guide-step" data-onboard-go="planner">
              <div><span class="guide-step-num">1</span><strong>Pick Dinners</strong></div>
              <div class="subtitle">Go to <em>Week Plan</em> and hit <strong>Auto-Fill Week</strong>, or type what's in your fridge.</div>
            </button>
            <button type="button" class="guide-step" data-onboard-go="grocery">
              <div><span class="guide-step-num">2</span><strong>Shop Easily</strong></div>
              <div class="subtitle">Open <em>Grocery List</em> — ingredients auto-merge by aisle and hide pantry staples.</div>
            </button>
            <button type="button" class="guide-step" data-onboard-go="atlas">
              <div><span class="guide-step-num">3</span><strong>Train Safely</strong></div>
              <div class="subtitle">Open <em>Form Atlas</em> or start a workout for form photos, Wger muscle maps &amp; kg targets.</div>
            </button>
          </div>
        </div>
      ` : ""}

      <div class="grid-3 mb-16">
        <div class="card">
          <div class="row-between">
            <span class="badge food">Tonight's Dinner</span>
            <div class="row" style="gap:5px;">
              ${dinner?.cooked ? `<span class="badge food">Cooked ✓</span>` : ""}
              ${dinner?.is_leftover ? `<span class="badge amber">Leftovers</span>` : ""}
              ${dinner ? effortBadge(dinner.effort) : ""}
            </div>
          </div>
          ${dinner ? `
            <h2 style="margin:10px 0 6px;font-size:20px;">${esc(dinner.title)}</h2>
            <p class="subtitle">${dinner.total_min} min${!state.settings.show_macros && dinner.protein_g ? ` · ~${dinner.protein_g}g protein` : ""}</p>
            ${state.settings.show_macros && d.day_macros && (d.day_macros.kcal > 0 || d.day_macros.protein_g > 0)
              ? `<div class="mt-8">${formatMacrosPill(d.day_macros, "Day")}</div>`
              : (state.settings.show_macros ? `<div class="mt-8">${formatMacrosPill(dinner)}</div>` : "")}
            <div class="btn-row mt-12">
              <button class="primary-btn" id="todayCookMode">Start Cook Mode</button>
              <button class="ghost-btn" id="todayViewRecipe">Recipe</button>
              <button class="ghost-btn" id="todaySwapDinner">Swap</button>
            </div>
          ` : `
            <h2 style="margin:10px 0 6px;font-size:19px;">Nothing planned yet</h2>
            <p class="subtitle">Check your fridge or auto-fill the week.</p>
            <div class="btn-row mt-12">
              <button class="primary-btn" id="todayPickDinner">Pick a Dinner</button>
            </div>
          `}
        </div>

        <div class="card">
          <div class="row-between">
            <span class="badge iron">${d.today_is_training_day ? "Training Day" : "Rest / Flex Day"}</span>
            <span class="badge">${d.week_workouts_count}/${d.week_workouts_target} this wk</span>
          </div>
          ${d.today_workout_done ? `
            <h2 style="margin:10px 0 6px;font-size:20px;">Session Done</h2>
            <p class="subtitle">Nice work — dinner and recovery are up next.</p>
            <div class="btn-row mt-12">
              <button class="ghost-btn" id="todayGoProgress">View Log</button>
              <button class="ghost-btn" id="todayOpenAtlas">Form Atlas</button>
            </div>
          ` : nextTpl ? `
            <h2 style="margin:10px 0 6px;font-size:20px;">${esc(nextTpl.name)}</h2>
            <p class="subtitle">~${nextTpl.est_minutes} min · ${nextTpl.exercises.length} exercises</p>
            <div class="btn-row mt-12">
              <button class="primary-btn iron" id="todayStartNext">Start Session</button>
              <button class="ghost-btn" id="todayOpenAtlas">Form Atlas</button>
            </div>
          ` : `<p class="subtitle mt-12">Create a workout routine to get started.</p>`}
        </div>

        <div class="card">
          <div class="row-between">
            <span class="badge">Desk Health &amp; Water</span>
            <span class="badge food">${postureCount} reset${postureCount === 1 ? "" : "s"} today</span>
          </div>
          <div class="row-between mt-12">
            <div>
              <strong style="font-size:22px;">${water}/8</strong> <span class="subtitle">glasses water</span>
            </div>
            <div class="btn-row">
              <button class="chip-btn" id="waterMinus">−</button>
              <button class="chip-btn active" id="waterPlus">+1 Cup</button>
            </div>
          </div>
          <div class="water-bar">
            ${Array.from({ length: 8 }, (_, i) => `<div class="water-cup ${i < water ? "filled" : ""}"></div>`).join("")}
          </div>
          <div class="btn-row mt-12">
            <button class="primary-btn" id="quickPostureBtn" style="flex:1;">3-Min Desk Posture Reset</button>
          </div>
        </div>
      </div>

      <div class="card mb-16">
        <div class="row-between mb-12">
          <h3 style="margin:0;font-size:15px;">This Week's Rhythm</h3>
          <div class="row" style="font-size:12px;color:var(--muted);">
            <span><span class="pill-dot iron-plan"></span> Planned gym</span>
            <span><span class="pill-dot iron-done"></span> Logged</span>
            <button class="chip-btn" id="todayOpenGrocery">Grocery List (${d.grocery_remaining} left)</button>
          </div>
        </div>
        <div class="week-strip">
          ${d.days.map((day) => `
            <div class="day-tile ${day.is_today ? "today" : ""}" role="button" tabindex="0" aria-label="${esc(day.label)} ${day.day_num}: ${day.dinner ? esc(day.dinner.title) : "Open dinner slot"}. Open Week Plan." data-date="${day.date}">
              <div>
                <div class="day-head">
                  <span>${day.label}</span>
                  <span>${day.day_num}</span>
                </div>
                <div class="day-meal ${day.dinner ? "" : "empty"}">
                  ${day.dinner ? esc(day.dinner.title) : "Open dinner slot"}
                  ${day.dinner?.is_leftover ? `<div style="font-size:10.5px;color:var(--amber);font-weight:700;">Leftovers</div>` : ""}
                </div>
              </div>
              <div class="day-status">
                <span class="pill-dot ${day.workout_done ? "iron-done" : (day.is_training_day ? "iron-plan" : "rest")}"></span>
                <span>${day.workout_done ? "Lifted" : (day.is_training_day ? "Gym day" : "Rest")}</span>
              </div>
            </div>
          `).join("")}
        </div>
      </div>
    `;

    wireResumeBanner(container);

    const dismissBtn = document.getElementById("dismissGuideBtn");
    if (dismissBtn) {
      dismissBtn.onclick = () => {
        localStorage.setItem("dfi_hide_onboarding", "1");
        renderToday();
      };
    }

    if (dinner) {
      document.getElementById("todayCookMode").onclick = runSafe(() => openCookMode(dinner.recipe_id));
      document.getElementById("todayViewRecipe").onclick = runSafe(() => openRecipeDetail(dinner.recipe_id));
      document.getElementById("todaySwapDinner").onclick = () => switchView("planner");
    } else {
      document.getElementById("todayPickDinner").onclick = () => switchView("planner");
    }
    if (d.today_workout_done) {
      document.getElementById("todayGoProgress").onclick = () => switchView("progress");
    } else if (nextTpl) {
      document.getElementById("todayStartNext").onclick = runSafe(() => startLiveWorkout(nextTpl.id));
    }
    const atlasBtn = document.getElementById("todayOpenAtlas");
    if (atlasBtn) {
      atlasBtn.onclick = () => {
        state.gymTab = "atlas";
        switchView("gym");
      };
    }
    document.getElementById("todayOpenGrocery").onclick = () => switchView("grocery");
    document.getElementById("waterPlus").onclick = runSafe(async () => {
      const next = Math.min(12, water + 1);
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ water_glasses: next }) });
      state.settings.water_glasses = next;
      renderToday();
    });
    document.getElementById("waterMinus").onclick = runSafe(async () => {
      const next = Math.max(0, water - 1);
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ water_glasses: next }) });
      state.settings.water_glasses = next;
      renderToday();
    });
    document.getElementById("quickPostureBtn").onclick = runSafe(startGuidedPostureReset);
    container.querySelectorAll("[data-onboard-go]").forEach((btn) => {
      btn.onclick = () => {
        const dest = btn.dataset.onboardGo;
        if (dest === "atlas") {
          state.gymTab = "atlas";
          switchView("gym");
        } else {
          switchView(dest);
        }
      };
    });
    container.querySelectorAll(".day-tile").forEach((el) => {
      const go = () => switchView("planner");
      el.onclick = go;
      bindActivateKey(el, go);
    });
  }

  /* ================= GUIDED 3-MIN DESK POSTURE RESET ================= */
  async function startGuidedPostureReset() {
    const all = await ensureExercisesLoaded();
    const names = ["Chin Tuck", "Wall Angels", "Thoracic Desk Opener", "Kneeling Hip Flexor Stretch"];
    const moves = [];
    names.forEach((n) => {
      const ex = all.find((e) => e.name === n);
      if (!ex) return;
      if (ex.metric_type === "per_side_sec") {
        moves.push({ ex, sideLabel: "Left Side (30s)", secs: 30 });
        moves.push({ ex, sideLabel: "Right Side (30s)", secs: 30 });
      } else {
        moves.push({ ex, sideLabel: "", secs: 40 });
      }
    });
    if (!moves.length) return toast("Posture exercises not found");

    let stepIdx = 0;

    function drawStep() {
      clearInterval(state.postureTimerId);
      const item = moves[stepIdx];
      const ex = item.ex;
      let secsLeft = item.secs;

      const body = `
        <div class="row-between mb-12">
          <div class="row" style="gap:6px;">
            <span class="badge food">Step ${stepIdx + 1} of ${moves.length}</span>
            ${item.sideLabel ? `<span class="badge iron">${esc(item.sideLabel)}</span>` : ""}
          </div>
          <div class="row">
            <strong id="postureTimerDisplay" style="font-size:20px;color:var(--food);">00:${String(secsLeft).padStart(2, "0")}</strong>
            <button class="chip-btn active" id="postureTimerBtn">Start ${secsLeft}s Timer</button>
          </div>
        </div>
        <h3 style="margin:0 0 10px;font-size:19px;">${esc(ex.name)}${item.sideLabel ? ` — ${esc(item.sideLabel)}` : ""}</h3>
        ${window.Diagrams.renderRealDemoHTML(ex)}
        <div class="guide-grid">
          ${window.Diagrams.renderMovementSVG(ex.movement_pattern, ex.name)}
          ${window.Diagrams.renderMuscleMapSVG(ex)}
        </div>
        <div class="callout-box good">
          <h4>Posture Checklist</h4>
          <ul>${(ex.posture_cues || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
        </div>
        <div class="callout-box">
          <h4>Do This Now</h4>
          <ol>${(ex.execution_steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
        </div>
      `;
      const footer = `
        <button class="ghost-btn" id="pPrev" ${stepIdx === 0 ? "disabled" : ""}>← Previous</button>
        <div class="btn-row">
          ${stepIdx < moves.length - 1
            ? `<button class="primary-btn" id="pNext">Next Step →</button>`
            : `<button class="primary-btn" id="pFinish">Finish Posture Reset ✓</button>`}
        </div>
      `;
      openModal("3-Min Desk Posture Reset", body, footer, true);

      document.getElementById("postureTimerBtn").onclick = (e) => {
        clearInterval(state.postureTimerId);
        const endAt = Date.now() + secsLeft * 1000;
        e.target.textContent = "Running…";
        state.postureTimerId = setInterval(() => {
          const rem = Math.max(0, Math.ceil((endAt - Date.now()) / 1000));
          secsLeft = rem;
          const disp = document.getElementById("postureTimerDisplay");
          if (disp) disp.textContent = `00:${String(rem).padStart(2, "0")}`;
          if (rem <= 0) {
            clearInterval(state.postureTimerId);
            playBeep();
            toast(`Done with ${ex.name}${item.sideLabel ? ` (${item.sideLabel})` : ""}!`);
          }
        }, 250);
      };
      const prevBtn = document.getElementById("pPrev");
      if (prevBtn) prevBtn.onclick = () => { if (stepIdx > 0) { stepIdx--; drawStep(); } };
      const nextBtn = document.getElementById("pNext");
      if (nextBtn) nextBtn.onclick = () => { stepIdx++; drawStep(); };
      const finBtn = document.getElementById("pFinish");
      if (finBtn) {
        finBtn.onclick = runSafe(async () => {
          clearInterval(state.postureTimerId);
          const nextCnt = Number(state.settings.posture_resets_today || 0) + 1;
          await api("/api/settings", { method: "PUT", body: JSON.stringify({ posture_resets_today: nextCnt }) });
          state.settings.posture_resets_today = nextCnt;
          closeModal();
          toast("Posture reset complete — shoulders & neck thanked you!");
          if (state.view === "today") renderToday();
        });
      }
    }

    drawStep();
  }

  /* ================= RECIPES, FRIDGE MATCHER & COOK MODE ================= */
  function renderRecipes() {
    const container = document.getElementById("view-recipes");
    const list = state.matches ? state.matches : state.recipes;
    const filtered = list.filter((r) => {
      if (state.effortFilter !== "all" && r.effort !== state.effortFilter) return false;
      if (state.recipeSearch) {
        const q = state.recipeSearch.toLowerCase();
        const hay = `${r.title} ${r.description} ${(r.tags || []).join(" ")} ${(r.ingredients || []).map((i) => i.name).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const quickChips = ["chicken", "eggs", "rice", "beef", "broccoli", "salmon", "tofu", "pasta", "avocado", "mushroom", "tuna"];

    container.innerHTML = `
      <div class="card mb-16">
        <div class="row-between mb-12">
          <div>
            <h3 style="margin:0;font-size:15px;">Fridge Matcher — what do you already have?</h3>
            <p class="subtitle">Type ingredients separated by commas; stocked pantry staples count automatically.</p>
          </div>
          ${state.matches ? `<button class="ghost-btn" id="clearMatchBtn">Clear Match</button>` : ""}
        </div>
        <div class="row" style="align-items:stretch;">
          <input class="input" id="fridgeInput" placeholder="e.g. chicken thigh, broccoli, eggs, garlic" value="${esc(state.fridgeInput)}" />
          <button class="primary-btn" id="runMatchBtn" style="white-space:nowrap;">Find Dinners</button>
        </div>
        <div class="tag-cloud mt-12">
          ${quickChips.map((chip) => `<button class="chip-btn" data-chip="${chip}">+ ${chip}</button>`).join("")}
        </div>
      </div>

      <div class="row-between mb-12">
        <div class="btn-row">
          ${["all", "lazy", "normal", "weekend"].map((eff) => `
            <button class="chip-btn ${state.effortFilter === eff ? "active" : ""}" data-eff="${eff}">
              ${eff === "all" ? "All effort" : (eff === "lazy" ? "Lazy ≤20m" : eff[0].toUpperCase() + eff.slice(1))}
            </button>
          `).join("")}
        </div>
        <input class="input" id="recipeSearch" style="max-width:250px;" placeholder="Search meals or tags…" value="${esc(state.recipeSearch)}" />
      </div>

      <div class="grid-cards">
        ${filtered.length ? filtered.map((r) => `
          <div class="card recipe-card">
            <div class="row-between">
              ${effortBadge(r.effort)}
              <span class="subtitle">${r.total_min}m${!state.settings.show_macros && r.protein_g ? ` · ${r.protein_g}g P` : ""}</span>
            </div>
            <h3>${esc(r.title)}</h3>
            <p class="recipe-desc">${esc(r.description)}</p>
            ${state.settings.show_macros ? `<div>${formatMacrosPill(r)}</div>` : ""}
            ${r.match ? `
              <div class="match-bar ${r.match.status}">
                ${r.match.status === "ready"
                  ? "Ready to cook right now!"
                  : r.match.status === "almost"
                    ? `Missing ${r.match.missing_count}: ${esc(r.match.missing.join(", "))}`
                    : `${r.match.coverage_pct}% match · missing ${r.match.missing_count}`}
              </div>
            ` : ""}
            <div class="tag-cloud">
              ${(r.tags || []).slice(0, 3).map((t) => `<span class="badge">${esc(t)}</span>`).join("")}
            </div>
            <div class="btn-row mt-12" style="margin-top:auto;">
              <button class="ghost-btn" data-open="${r.id}">Recipe</button>
              <button class="ghost-btn" data-cook="${r.id}">Cook Mode</button>
              <button class="primary-btn" data-plan="${r.id}">+ Week</button>
            </div>
          </div>
        `).join("") : `<div class="card empty-state">No recipes match that filter yet.</div>`}
      </div>
    `;

    document.getElementById("runMatchBtn").onclick = runSafe(runFridgeMatch);
    document.getElementById("fridgeInput").onkeydown = (e) => { if (e.key === "Enter") runSafe(runFridgeMatch)(); };
    if (state.matches) {
      document.getElementById("clearMatchBtn").onclick = () => {
        state.matches = null;
        state.fridgeInput = "";
        renderRecipes();
      };
    }
    container.querySelectorAll("[data-chip]").forEach((btn) => {
      btn.onclick = () => {
        const inp = document.getElementById("fridgeInput");
        const cur = inp.value.split(",").map((x) => x.trim()).filter(Boolean);
        if (!cur.includes(btn.dataset.chip)) cur.push(btn.dataset.chip);
        inp.value = cur.join(", ");
        state.fridgeInput = inp.value;
      };
    });
    container.querySelectorAll("[data-eff]").forEach((btn) => {
      btn.onclick = () => { state.effortFilter = btn.dataset.eff; renderRecipes(); };
    });
    document.getElementById("recipeSearch").oninput = (e) => {
      const pos = e.target.selectionStart;
      state.recipeSearch = e.target.value;
      renderRecipes();
      const inp = document.getElementById("recipeSearch");
      if (inp) {
        inp.focus();
        if (typeof pos === "number") inp.setSelectionRange(pos, pos);
      }
    };
    container.querySelectorAll("[data-open]").forEach((btn) => {
      btn.onclick = runSafe(() => openRecipeDetail(Number(btn.dataset.open)));
    });
    container.querySelectorAll("[data-cook]").forEach((btn) => {
      btn.onclick = runSafe(() => openCookMode(Number(btn.dataset.cook)));
    });
    container.querySelectorAll("[data-plan]").forEach((btn) => {
      btn.onclick = runSafe(() => openAssignDayModal(Number(btn.dataset.plan)));
    });
  }

  async function runFridgeMatch() {
    const val = document.getElementById("fridgeInput").value.trim();
    state.fridgeInput = val;
    if (!val) {
      state.matches = null;
      renderRecipes();
      return;
    }
    const res = await api("/api/recipes/match", {
      method: "POST",
      body: JSON.stringify({ have_items: val, include_pantry: true }),
    });
    state.matches = res.matches;
    renderRecipes();
    toast(`Ranked ${res.matches.length} meals by what you have`);
  }

  async function getRecipeById(recipeId) {
    let rec = state.recipes.find((x) => x.id === recipeId);
    if (!rec) {
      const res = await api("/api/recipes");
      state.recipes = res.recipes;
      rec = res.recipes.find((x) => x.id === recipeId);
    }
    return rec;
  }

  function formatScaledQty(qty, scale) {
    const val = Number(qty || 0) * scale;
    return formatNum(val);
  }

  async function openRecipeDetail(recipeId) {
    const rec = await getRecipeById(recipeId);
    if (!rec) return;
    let servings = Math.max(1, Number(rec.servings || 2));
    const baseServings = servings;

    function draw() {
      const scale = servings / baseServings;
      const body = `
        <div class="row-between mb-12">
          <div class="btn-row">
            ${effortBadge(rec.effort)}
            <span class="badge">Prep ${rec.prep_min}m · Cook ${rec.cook_min}m</span>
            ${!state.settings.show_macros && rec.protein_g ? `<span class="badge food">~${rec.protein_g}g protein / serving</span>` : ""}
            ${state.settings.show_macros ? formatMacrosPill(rec) : ""}
          </div>
          <div class="scaler-pill">
            <button type="button" id="rdMinus" title="Decrease servings">−</button>
            <span>Serves ${servings}</span>
            <button type="button" id="rdPlus" title="Increase servings">+</button>
          </div>
        </div>
        <p style="margin-top:0;">${esc(rec.description)}</p>
        ${rec.notes ? `<div class="callout-box" style="margin-bottom:12px;"><strong>Notes:</strong> ${esc(rec.notes)}</div>` : ""}
        <div class="mb-16">${window.Diagrams.renderMealVisualSVG(rec)}</div>
        <h4>Ingredients (${servings} serving${servings === 1 ? "" : "s"})</h4>
        <ul>
          ${(rec.ingredients || []).map((i) => `<li><strong>${formatScaledQty(i.qty, scale)} ${esc(i.unit || "")}</strong> ${esc(i.name)} ${i.optional ? '<span class="subtitle">(optional)</span>' : ""}</li>`).join("")}
        </ul>
        <h4>Steps</h4>
        <ol>
          ${(rec.steps || []).map((s) => `<li style="margin-bottom:6px;">${esc(s)}</li>`).join("")}
        </ol>
      `;
      const footer = `
        <button class="danger-btn" id="mDelRec">Delete</button>
        <div class="btn-row">
          <button class="ghost-btn" id="mEditRec">Edit</button>
          <button class="ghost-btn" id="mAddWeek">Add to Week</button>
          <button class="primary-btn" id="mCookMode">Start Cook Mode</button>
        </div>
      `;
      openModal(rec.title, body, footer, true);
      document.getElementById("rdMinus").onclick = () => { if (servings > 1) { servings--; draw(); } };
      document.getElementById("rdPlus").onclick = () => { if (servings < 16) { servings++; draw(); } };
      document.getElementById("mEditRec").onclick = () => openRecipeEditor(rec);
      document.getElementById("mAddWeek").onclick = runSafe(() => openAssignDayModal(rec.id, servings));
      document.getElementById("mCookMode").onclick = runSafe(() => openCookMode(rec.id, servings));
      document.getElementById("mDelRec").onclick = runSafe(async () => {
        if (!confirm(`Delete "${rec.title}"?`)) return;
        await api(`/api/recipes/${rec.id}`, { method: "DELETE" });
        await refreshFridgeMatchesIfActive();
        closeModal();
        toast("Recipe deleted");
        await renderActiveView();
      });
    }
    draw();
  }

  async function openCookMode(recipeId, initialServings = null) {
    const rec = await getRecipeById(recipeId);
    if (!rec) return;
    stopCookTimer();

    const baseServings = Math.max(1, Number(rec.servings || 2));
    let servings = Math.max(1, Number(initialServings || baseServings));
    const checkedSteps = new Set();
    const checkedIngs = new Set();

    function paintIngredients() {
      const scale = servings / baseServings;
      const listEl = document.getElementById("cookIngList");
      const lbl = document.getElementById("cookServingsVal");
      if (lbl) lbl.textContent = `Serves ${servings}`;
      if (!listEl) return;
      listEl.innerHTML = (rec.ingredients || []).map((i, idx) => `
        <label class="row" style="align-items:flex-start;cursor:pointer;">
          <input type="checkbox" data-cing="${idx}" ${checkedIngs.has(idx) ? "checked" : ""} style="margin-top:3px;accent-color:var(--food);" />
          <span><strong>${formatScaledQty(i.qty, scale)} ${esc(i.unit || "")}</strong> ${esc(i.name)}${i.optional ? ' <span class="subtitle">(opt)</span>' : ""}</span>
        </label>
      `).join("");
      listEl.querySelectorAll("[data-cing]").forEach((cb) => {
        cb.onchange = () => {
          const i = Number(cb.dataset.cing);
          if (cb.checked) checkedIngs.add(i); else checkedIngs.delete(i);
        };
      });
    }

    const stepHtml = (rec.steps || []).map((step, idx) => {
      const mMin = step.match(/(\d+(?:\.\d+)?)(?:\s*[–-]\s*(\d+(?:\.\d+)?))?\s*(?:min|minute)/i);
      const mHr = step.match(/(\d+(?:\.\d+)?)\s*(?:hr|hour)/i);
      const mins = mMin ? Math.ceil(Number(mMin[2] || mMin[1])) : (mHr ? Math.ceil(Number(mHr[1]) * 60) : 0);
      return `
        <div class="cook-step" id="cookStep-${idx}">
          <input type="checkbox" data-cstep="${idx}" ${checkedSteps.has(idx) ? "checked" : ""} />
          <div style="flex:1;">
            <div><strong>Step ${idx + 1}.</strong> ${esc(step)}</div>
            ${mins > 0 ? `<button class="chip-btn active mt-8" data-cook-timer="${mins}">⏱ Start ${mins}m Timer</button>` : ""}
          </div>
        </div>
      `;
    }).join("");
    requestWakeLock();

    const body = `
      <div class="cook-timer-bar hidden" id="cookTimerBar">
        <span id="cookTimerLabel">Kitchen Timer: 00:00</span>
        <div class="btn-row">
          <button class="chip-btn" id="cookTimerPlus">+1m</button>
          <button class="chip-btn" id="cookTimerStop">Stop</button>
        </div>
      </div>
      <div class="row-between mb-12">
        <div style="flex:1;">${window.Diagrams.renderMealVisualSVG(rec)}</div>
      </div>
      <div class="cook-grid">
        <div class="card" style="padding:14px;">
          <div class="row-between mb-12">
            <h4 style="margin:0;">1. Ingredients</h4>
            <div class="scaler-pill">
              <button type="button" id="cmMinus">−</button>
              <span id="cookServingsVal">Serves ${servings}</span>
              <button type="button" id="cmPlus">+</button>
            </div>
          </div>
          <div class="stack" id="cookIngList" style="gap:8px;font-size:13.5px;"></div>
        </div>
        <div>
          <h4 style="margin:0 0 10px;">2. Follow One Step at a Time</h4>
          ${stepHtml}
        </div>
      </div>
    `;
    const footer = `
      <span class="subtitle">Check off each step as you go — timers chime when ready.</span>
      <button class="primary-btn" id="cookDoneBtn">Dinner's Ready ✓</button>
    `;
    openModal(`Cook Mode — ${rec.title}`, body, footer, true);
    paintIngredients();

    document.getElementById("cmMinus").onclick = () => { if (servings > 1) { servings--; paintIngredients(); } };
    document.getElementById("cmPlus").onclick = () => { if (servings < 16) { servings++; paintIngredients(); } };

    document.querySelectorAll("[data-cstep]").forEach((cb) => {
      cb.onchange = () => {
        const idx = Number(cb.dataset.cstep);
        if (cb.checked) checkedSteps.add(idx); else checkedSteps.delete(idx);
        document.getElementById(`cookStep-${idx}`)?.classList.toggle("done", cb.checked);
      };
    });
    document.querySelectorAll("[data-cook-timer]").forEach((btn) => {
      btn.onclick = () => {
        const mins = Number(btn.dataset.cookTimer);
        startCookTimer(mins * 60);
        document.querySelectorAll("[data-cook-timer]").forEach((b) => {
          b.textContent = `⏱ Start ${b.dataset.cookTimer}m Timer`;
        });
        btn.textContent = `⏱ Running (${mins}m)`;
        toast(`Started ${mins}-minute kitchen timer`);
      };
    });
    document.getElementById("cookTimerPlus").onclick = () => { state.cookEndTime += 60000; };
    document.getElementById("cookTimerStop").onclick = () => {
      stopCookTimer();
      document.getElementById("cookTimerBar").classList.add("hidden");
    };
    document.getElementById("cookDoneBtn").onclick = runSafe(async () => {
      const td = state.dashboard?.today_dinner;
      if (td && td.recipe_id === rec.id && td.plan_id && !td.cooked) {
        stopCookTimer();
        closeModal(true);
        openPerishableCheckModal({
          planId: td.plan_id,
          recipe: rec,
          onDone: async () => {
            if (state.view === "today" || state.view === "planner") {
              await renderActiveView();
            }
          },
        });
        return;
      }
      closeModal(true);
      toast("Enjoy your meal!");
    });
  }

  function startCookTimer(seconds) {
    stopCookTimer();
    state.cookEndTime = Date.now() + seconds * 1000;
    const bar = document.getElementById("cookTimerBar");
    const label = document.getElementById("cookTimerLabel");
    bar.classList.remove("hidden");
    const draw = () => {
      const rem = Math.max(0, Math.ceil((state.cookEndTime - Date.now()) / 1000));
      const m = String(Math.floor(rem / 60)).padStart(2, "0");
      const s = String(rem % 60).padStart(2, "0");
      label.textContent = `Kitchen Timer: ${m}:${s}`;
      if (rem <= 0) {
        stopCookTimer();
        bar.classList.add("hidden");
        playBeep();
        toast("Kitchen timer finished!");
      }
    };
    draw();
    state.cookTimerId = setInterval(draw, 250);
  }

  async function openAssignDayModal(recipeId, defaultServings = null) {
    const start = state.weekStart || state.dashboard?.week_start;
    const todayStr = state.dashboard?.today || localTodayISO();
    const planRes = await api(`/api/plan?week_start=${encodeURIComponent(start)}`);
    const byDate = {};
    (planRes.entries || []).forEach((e) => { if (e.slot === "dinner") byDate[e.plan_date] = e; });

    const opts = [];
    let defaultDate = shiftWeek(start, 0);
    for (let i = 0; i < 7; i++) {
      const d = shiftWeek(start, i);
      if (d === todayStr) defaultDate = d;
      const existing = byDate[d];
      const existingLabel = existing?.recipe?.title ? ` — replaces "${existing.recipe.title}"` : " — (open)";
      opts.push(`<option value="${d}">${DAY_NAMES[i]} · ${d}${d === todayStr ? " (Today)" : ""}${esc(existingLabel)}</option>`);
    }
    const initServ = defaultServings || state.settings.default_servings || 2;
    openModal(
      "Add to Week Plan",
      `
        <label class="field-label">Day (Week of ${esc(start)})</label>
        <select class="select mb-12" id="assignDate">${opts.join("")}</select>
        <div class="grid-2">
          <div>
            <label class="field-label">Servings</label>
            <input class="input" type="number" id="assignServings" min="1" max="16" value="${initServ}" />
          </div>
          <div class="row" style="padding-top:20px;">
            <input type="checkbox" id="assignLeftover" />
            <label for="assignLeftover" style="font-size:13px;cursor:pointer;">Use Leftovers</label>
          </div>
        </div>
      `,
      `<button class="ghost-btn" id="cancelAssign">Cancel</button><button class="primary-btn" id="confirmAssign">Save</button>`
    );
    document.getElementById("assignDate").value = defaultDate;
    document.getElementById("cancelAssign").onclick = closeModal;
    document.getElementById("confirmAssign").onclick = runSafe(async () => {
      await api("/api/plan", {
        method: "POST",
        body: JSON.stringify({
          plan_date: document.getElementById("assignDate").value,
          slot: "dinner",
          recipe_id: recipeId,
          servings: Number(document.getElementById("assignServings").value || initServ),
          is_leftover: document.getElementById("assignLeftover").checked,
        }),
      });
      closeModal();
      await refreshCore();
      toast("Added to your week & grocery list updated");
      if (state.view === "planner" || state.view === "today") await renderActiveView();
    });
  }

  function openRecipeEditor(rec) {
    const isEdit = !!rec;
    const ings = rec?.ingredients?.length ? rec.ingredients : [{ name: "", qty: "", unit: "", aisle: "Produce", optional: false }];
    openModal(
      isEdit ? "Edit Recipe" : "New Recipe",
      `
        <div class="stack">
          <div><label class="field-label">Title</label><input class="input" id="reTitle" value="${esc(rec?.title || "")}" placeholder="e.g. Chicken Teriyaki Bowl" /></div>
          <div><label class="field-label">Short Description</label><input class="input" id="reDesc" value="${esc(rec?.description || "")}" /></div>
          <div class="grid-4">
            <div><label class="field-label">Effort</label><select class="select" id="reEffort">
              <option value="lazy" ${rec?.effort === "lazy" ? "selected" : ""}>Lazy (≤20m)</option>
              <option value="normal" ${(!rec || rec?.effort === "normal") ? "selected" : ""}>Normal</option>
              <option value="weekend" ${rec?.effort === "weekend" ? "selected" : ""}>Weekend</option>
            </select></div>
            <div><label class="field-label">Prep (min)</label><input class="input" type="number" min="0" id="rePrep" value="${rec ? rec.prep_min : 5}" /></div>
            <div><label class="field-label">Cook (min)</label><input class="input" type="number" min="0" id="reCook" value="${rec ? rec.cook_min : 15}" /></div>
            <div><label class="field-label">Servings</label><input class="input" type="number" min="1" max="16" id="reServings" value="${rec ? rec.servings : (state.settings.default_servings || 2)}" /></div>
          </div>
          <div class="grid-4">
            <div><label class="field-label">Calories (kcal)</label><input class="input" type="number" min="0" id="reKcal" value="${rec?.kcal ?? ""}" placeholder="e.g. 540" /></div>
            <div><label class="field-label">Protein (g)</label><input class="input" type="number" min="0" id="reProt" value="${rec?.protein_g ?? ""}" placeholder="e.g. 42" /></div>
            <div><label class="field-label">Carbs (g)</label><input class="input" type="number" min="0" id="reCarbs" value="${rec?.carbs_g ?? ""}" placeholder="e.g. 52" /></div>
            <div><label class="field-label">Fat (g)</label><input class="input" type="number" min="0" id="reFat" value="${rec?.fat_g ?? ""}" placeholder="e.g. 14" /></div>
          </div>
          <div><label class="field-label">Tags (comma separated)</label><input class="input" id="reTags" value="${esc((rec?.tags || []).join(", "))}" placeholder="High Protein, Quick, One-Pan" /></div>
          <div>
            <div class="row-between mb-12">
              <label class="field-label" style="margin:0;">Ingredients (supports fractions like 1/2 or 1 1/2 · auto-detects aisle)</label>
              <button class="chip-btn" id="reAddIng" type="button">+ Ingredient</button>
            </div>
            <div id="reIngRows"></div>
          </div>
          <div><label class="field-label">Steps (one per line)</label><textarea class="textarea" id="reSteps">${esc((rec?.steps || []).join("\n"))}</textarea></div>
          <div><label class="field-label">Notes (optional)</label><textarea class="textarea" id="reNotes" style="min-height:58px;" placeholder="Meal prep tips, spice swaps, reheating notes…">${esc(rec?.notes || "")}</textarea></div>
        </div>
      `,
      `<button class="ghost-btn" id="reCancel">Cancel</button><button class="primary-btn" id="reSave">${isEdit ? "Save Changes" : "Create Recipe"}</button>`,
      true
    );

    const wrap = document.getElementById("reIngRows");
    function addIngRow(i = { name: "", qty: "", unit: "", aisle: "Produce", optional: false }) {
      const row = document.createElement("div");
      row.className = "ing-editor-row";
      const initAisle = i.aisle || guessAisleClient(i.name || "");
      const aisles = state.aisles.length
        ? state.aisles
        : ["Produce", "Meat & Seafood", "Dairy & Eggs", "Bakery", "Pantry & Dry Goods", "Spices & Sauces", "Frozen", "Drinks & Snacks", "Household", "Other"];
      row.innerHTML = `
        <input class="input ing-name" placeholder="Ingredient" value="${esc(i.name || "")}" />
        <input class="input ing-qty" placeholder="Qty" value="${esc(i.qty || "")}" title="Numbers or fractions like 1/2, 1 1/2" />
        <input class="input ing-unit" placeholder="Unit" value="${esc(i.unit || "")}" />
        <select class="select ing-aisle" data-manual="${i.name ? "1" : "0"}">
          ${aisles.map((a) => `<option value="${esc(a)}" ${a === initAisle ? "selected" : ""}>${esc(a)}</option>`).join("")}
        </select>
        <label class="row" style="gap:4px;font-size:11.5px;color:var(--muted);cursor:pointer;">
          <input type="checkbox" class="ing-opt" ${i.optional ? "checked" : ""} /> Opt
        </label>
        <button class="icon-btn sm" type="button" aria-label="Remove ingredient" title="Remove">✕</button>
      `;
      const nameInp = row.querySelector(".ing-name");
      const aisleSel = row.querySelector(".ing-aisle");
      aisleSel.onchange = () => { aisleSel.dataset.manual = "1"; };
      nameInp.oninput = () => {
        if (aisleSel.dataset.manual !== "1") {
          const guessed = guessAisleClient(nameInp.value);
          if (state.aisles.includes(guessed)) aisleSel.value = guessed;
        }
      };
      row.querySelector("button").onclick = () => row.remove();
      wrap.appendChild(row);
    }
    ings.forEach(addIngRow);
    document.getElementById("reAddIng").onclick = () => addIngRow();
    document.getElementById("reCancel").onclick = closeModal;
    document.getElementById("reSave").onclick = runSafe((e) =>
      withButtonLock(e.currentTarget, async () => {
        const optInt = (id) => {
          const raw = document.getElementById(id).value.trim();
          return raw === "" ? null : Number(raw);
        };
        const payload = {
          title: document.getElementById("reTitle").value.trim(),
          description: document.getElementById("reDesc").value.trim(),
          effort: document.getElementById("reEffort").value,
          prep_min: Math.max(0, Number(document.getElementById("rePrep").value || 0)),
          cook_min: Math.max(0, Number(document.getElementById("reCook").value || 0)),
          servings: Math.max(1, Number(document.getElementById("reServings").value || 2)),
          protein_g: optInt("reProt"),
          kcal: optInt("reKcal"),
          carbs_g: optInt("reCarbs"),
          fat_g: optInt("reFat"),
          tags: document.getElementById("reTags").value.split(",").map((x) => x.trim()).filter(Boolean),
          steps: document.getElementById("reSteps").value.split("\n").map((x) => x.trim()).filter(Boolean),
          notes: document.getElementById("reNotes").value.trim(),
          ingredients: Array.from(wrap.querySelectorAll(".ing-editor-row")).map((row) => ({
            name: row.querySelector(".ing-name").value.trim(),
            qty: parseFraction(row.querySelector(".ing-qty").value),
            unit: row.querySelector(".ing-unit").value.trim(),
            aisle: row.querySelector(".ing-aisle").value,
            optional: row.querySelector(".ing-opt").checked,
          })).filter((x) => x.name),
        };
        if (!payload.title) return toast("Please enter a recipe title");
        await api(isEdit ? `/api/recipes/${rec.id}` : "/api/recipes", {
          method: isEdit ? "PUT" : "POST",
          body: JSON.stringify(payload),
        });
        await refreshFridgeMatchesIfActive();
        closeModal();
        toast(isEdit ? "Recipe updated" : "Recipe saved");
        await renderActiveView();
      })
    );
  }

  /* ================= WEEK PLANNER ================= */
  function renderPlanner(planRes) {
    const container = document.getElementById("view-planner");
    const todayStr = state.dashboard?.today || localTodayISO();
    const training = new Set(state.settings.training_days || [0, 1, 3, 4]);
    const byDate = {};
    (planRes.entries || []).forEach((e) => { if (e.slot === "dinner") byDate[e.plan_date] = e; });

    let rowsHtml = "";
    for (let i = 0; i < 7; i++) {
      const d = shiftWeek(planRes.week_start, i);
      const entry = byDate[d];
      const dm = planRes.day_macros?.[d];
      const isToday = d === todayStr;
      const isGym = training.has(i);
      rowsHtml += `
        <div class="planner-row ${isToday ? "today-row" : ""}">
          <div>
            <strong>${DAY_NAMES[i]}</strong>
            <div class="subtitle">${d.slice(5)}</div>
            ${isGym ? `<span class="badge iron" style="margin-top:4px;">Gym day</span>` : `<span class="badge" style="margin-top:4px;">Rest</span>`}
          </div>
          <div>
            <select class="select plan-select" data-date="${d}">
              <option value="">— Empty dinner slot —</option>
              ${state.recipes.map((r) => `<option value="${r.id}" ${entry && entry.recipe_id === r.id ? "selected" : ""}>${esc(r.title)} (${r.total_min}m${r.protein_g ? `, ${r.protein_g}g P` : ""})</option>`).join("")}
            </select>
            <div class="row" style="gap:8px;margin-top:4px;flex-wrap:wrap;">
              ${state.settings.show_macros && dm && (dm.kcal > 0 || dm.protein_g > 0) ? formatMacrosPill(dm) : ""}
              ${entry?.note ? `<span class="subtitle" style="margin:0;">${esc(entry.note)}</span>` : ""}
              ${entry?.is_leftover ? `<span class="badge amber">Leftovers · skipped from grocery list</span>` : ""}
            </div>
          </div>
          <div class="btn-row">
            ${entry ? `<button class="chip-btn" data-cook-rid="${entry.recipe_id}">Cook</button>` : ""}
            ${entry ? `<button class="chip-btn amber ${entry.is_leftover ? "active" : ""}" data-leftover-id="${entry.id}" data-leftover="${entry.is_leftover ? 0 : 1}" title="Batch leftovers won't add duplicate ingredients to your grocery list">${entry.is_leftover ? "Leftovers ✓" : "Use Leftovers"}</button>` : ""}
            ${entry ? `<button class="chip-btn ${entry.cooked ? "active" : ""}" data-cooked-id="${entry.id}" data-cooked="${entry.cooked ? 0 : 1}">${entry.cooked ? "Cooked ✓" : "Mark Cooked"}</button>` : ""}
          </div>
        </div>
      `;
    }

    container.innerHTML = `
      <div class="card">${rowsHtml}</div>
      <div class="row-between mt-16">
        <span class="subtitle">Any change here automatically rebuilds your Grocery List (Leftovers skip shopping).</span>
        <button class="primary-btn" id="plannerGoGrocery">Open Grocery List →</button>
      </div>
    `;

    container.querySelectorAll(".plan-select").forEach((sel) => {
      sel.onchange = runSafe(async () => {
        await api("/api/plan", {
          method: "POST",
          body: JSON.stringify({
            plan_date: sel.dataset.date,
            slot: "dinner",
            recipe_id: sel.value ? Number(sel.value) : null,
            servings: state.settings.default_servings || 2,
          }),
        });
        await refreshCore();
        toast("Dinner plan updated");
        await renderActiveView();
      });
    });
    container.querySelectorAll("[data-cook-rid]").forEach((btn) => {
      btn.onclick = runSafe(() => openCookMode(Number(btn.dataset.cookRid)));
    });
    container.querySelectorAll("[data-leftover-id]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        const nextVal = btn.dataset.leftover === "1";
        await api(`/api/plan/${btn.dataset.leftoverId}`, {
          method: "PUT",
          body: JSON.stringify({ is_leftover: nextVal }),
        });
        await refreshCore();
        toast(nextVal ? "Marked as Leftovers — skipped from Grocery List" : "Included in Grocery List again");
        await renderActiveView();
      });
    });
    container.querySelectorAll("[data-cooked-id]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        const pid = Number(btn.dataset.cookedId);
        const markCooked = btn.dataset.cooked === "1";
        if (markCooked) {
          const entry = (planRes.entries || []).find((e) => e.id === pid);
          const rec = entry?.recipe || (entry ? await getRecipeById(entry.recipe_id) : null);
          openPerishableCheckModal({
            planId: pid,
            recipe: rec,
            onDone: async () => { await renderActiveView(); },
          });
          return;
        }
        await api(`/api/plan/${pid}`, {
          method: "PUT",
          body: JSON.stringify({ cooked: false }),
        });
        await renderActiveView();
      });
    });
    document.getElementById("plannerGoGrocery").onclick = () => switchView("grocery");
  }

  /* ================= GROCERY LIST ================= */
  function renderGrocery() {
    const g = state.grocery;
    const container = document.getElementById("view-grocery");
    container.innerHTML = `
      <div class="card mb-16">
        <form id="manualAddForm" class="row" style="flex:1;flex-wrap:wrap;min-width:0;">
          <input class="input" id="mName" style="flex:2;min-width:180px;" placeholder="Quick add extra item (e.g. bananas, oat milk, dish soap)" />
          <input class="input" id="mQty" style="width:78px;" placeholder="Qty" />
          <input class="input" id="mUnit" style="width:86px;" placeholder="Unit" />
          <button class="primary-btn" type="submit">+ Add</button>
        </form>
      </div>

      ${g.skipped_pantry.length ? `
        <div class="card mb-16" style="padding:12px 16px;background:var(--food-soft);border-color:transparent;">
          <div class="row-between">
            <span style="font-size:13px;"><strong>${g.skipped_pantry.length} pantry item${g.skipped_pantry.length === 1 ? "" : "s"} hidden</strong> (already in stock): ${esc(g.skipped_pantry.map((x) => x.name).join(", "))}</span>
            <button class="chip-btn" id="editPantryShortcut">Manage Pantry</button>
          </div>
        </div>
      ` : ""}

      ${g.aisles.length ? `
        <div class="grid-2">
          ${g.aisles.map((bucket) => `
            <div class="card aisle-card">
              <h3>${esc(bucket.aisle)}</h3>
              ${bucket.items.map((item) => `
                <div class="grocery-item ${item.checked ? "checked" : ""}">
                  <label class="row" style="flex:1;min-width:0;cursor:pointer;gap:10px;">
                    <input type="checkbox" data-key="${esc(item.key)}" ${item.checked ? "checked" : ""} />
                    <div style="min-width:0;flex:1;">
                      <div class="g-name">${esc(item.name)}${item.optional ? ' <span class="subtitle">(opt)</span>' : ""}</div>
                      <div class="g-meta">${esc(item.sources.join(" · "))}</div>
                    </div>
                    <div class="g-amount">${esc(item.amount)}</div>
                  </label>
                  ${item.is_manual ? `<button class="icon-btn sm" type="button" aria-label="Remove ${esc(item.name)}" data-del-manual="${item.manual_id}">✕</button>` : ""}
                </div>
              `).join("")}
            </div>
          `).join("")}
        </div>
      ` : `<div class="card empty-state">Nothing on your list yet. Add meals in Week Plan or quick-add above.</div>`}
    `;

    document.getElementById("manualAddForm").onsubmit = runSafe(async (e) => {
      e.preventDefault();
      const name = document.getElementById("mName").value.trim();
      if (!name) return;
      await api("/api/grocery/manual", {
        method: "POST",
        body: JSON.stringify({
          name,
          qty: parseFraction(document.getElementById("mQty").value),
          unit: document.getElementById("mUnit").value.trim(),
        }),
      });
      toast(`Added ${name}`);
      await renderActiveView();
    });
    const editBtn = document.getElementById("editPantryShortcut");
    if (editBtn) {
      editBtn.onclick = runSafe(async () => {
        await switchView("settings");
        const pInp = document.getElementById("pName");
        if (pInp) {
          pInp.scrollIntoView({ behavior: "smooth", block: "center" });
          pInp.focus();
        }
      });
    }

    container.querySelectorAll('input[type="checkbox"][data-key]').forEach((cb) => {
      cb.onchange = runSafe(async () => {
        const key = cb.dataset.key;
        const checked = cb.checked;
        const row = cb.closest(".grocery-item");
        let itemRef = null;
        if (state.grocery?.aisles) {
          for (const bucket of state.grocery.aisles) {
            const found = bucket.items.find((it) => it.key === key);
            if (found) { itemRef = found; break; }
          }
        }
        const prevChecked = itemRef ? !!itemRef.checked : !checked;
        const applyCounts = (isChk) => {
          if (itemRef) itemRef.checked = isChk;
          if (row) row.classList.toggle("checked", isChk);
          if (state.grocery?.aisles) {
            let total = 0;
            let done = 0;
            for (const bucket of state.grocery.aisles) {
              for (const it of bucket.items) {
                total++;
                if (it.checked) done++;
              }
            }
            const rem = Math.max(0, total - done);
            state.grocery.checked_count = done;
            state.grocery.remaining_count = rem;
            const badgeEl = document.getElementById("groceryBadge");
            if (badgeEl) badgeEl.textContent = rem;
            const subEl = document.getElementById("pageSubtitle");
            if (subEl && state.view === "grocery") {
              subEl.textContent = `${rem} remaining · merged from week of ${state.grocery.week_start}`;
            }
          }
        };
        applyCounts(checked);
        try {
          await api("/api/grocery/check", {
            method: "POST",
            body: JSON.stringify({
              key,
              checked,
              week_start: state.weekStart,
            }),
          });
        } catch (err) {
          cb.checked = prevChecked;
          applyCounts(prevChecked);
          throw err;
        }
      });
    });
    container.querySelectorAll("[data-del-manual]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        await api(`/api/grocery/manual/${btn.dataset.delManual}`, { method: "DELETE" });
        await renderActiveView();
      });
    });
  }

  function copyGroceryText() {
    if (!state.grocery || !state.grocery.aisles.length) return toast("List is empty");
    const lines = [];
    for (const bucket of state.grocery.aisles) {
      const unchecked = bucket.items.filter((i) => !i.checked);
      if (!unchecked.length) continue;
      lines.push(`## ${bucket.aisle}`);
      unchecked.forEach((i) => lines.push(`- [ ] ${i.name}${i.amount ? ` — ${i.amount}` : ""}`));
      lines.push("");
    }
    const txt = lines.join("\n").trim();
    if (!txt) return toast("No unchecked grocery items to copy!");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(
        () => toast("Grocery list copied for your phone / notes!"),
        () => toast("Could not access clipboard")
      );
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = txt;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast("Grocery list copied!");
  }

  /* ================= GYM, POSTURE & EXERCISE ATLAS ================= */
  function renderGym() {
    const container = document.getElementById("view-gym");
    const subNav = `
      ${renderResumeBannerHTML()}
      <div class="row-between mb-16">
        <div class="subtabs">
          <button class="subtab-btn ${state.gymTab === "routines" ? "active" : ""}" data-gtab="routines">Workout Routines (${state.templates.length})</button>
          <button class="subtab-btn ${state.gymTab === "atlas" ? "active" : ""}" data-gtab="atlas">Form Atlas (${state.exercises.length})</button>
        </div>
        <button class="ghost-btn" id="gymPostureQuickBtn">3-Min Desk Posture Reset</button>
      </div>
    `;

    if (state.gymTab === "routines") {
      container.innerHTML = `
        ${subNav}
        <div class="grid-2">
          ${state.templates.map((t) => `
            <div class="card stack">
              <div class="row-between">
                <span class="badge iron">${esc(t.day_hint || "Custom")}</span>
                <span class="subtitle">~${t.est_minutes} min</span>
              </div>
              <div>
                <h3 style="margin:0 0 4px;font-size:18px;">${esc(t.name)}</h3>
                <p class="subtitle" style="margin:0;">${esc(t.focus)}</p>
              </div>
              <div style="border-top:1px solid var(--border);padding-top:10px;" class="stack">
                ${t.exercises.map((ex) => {
                  const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
                  const targetTxt = `${ex.target_sets}×${ex.rep_min}–${ex.rep_max}${isTimed ? "s" : ""}`;
                  const badgeTxt = ex.suggestion?.action === "increase_weight"
                    ? `↑ ${formatWeight(ex.suggestion.suggested_weight)}`
                    : ex.suggestion?.action === "add_seconds"
                      ? `↑ ${ex.suggestion.suggested_reps}s`
                      : (ex.last_sets?.length ? (isTimed ? `${Math.max(...ex.last_sets.map((s) => s.reps))}s` : formatWeight(Math.max(...ex.last_sets.map((s) => s.weight_kg)))) : "New");
                  return `
                    <div class="row-between" style="font-size:13px;">
                      <div style="min-width:0;">
                        <strong>${esc(ex.exercise_name)}</strong>
                        <span class="subtitle"> · ${targetTxt}</span>
                      </div>
                      <div class="row" style="gap:6px;flex-shrink:0;">
                        <span class="badge ${ex.suggestion?.action === "increase_weight" || ex.suggestion?.action === "add_seconds" ? "iron" : ""}">${badgeTxt}</span>
                        <button class="chip-btn" data-guide-ex="${ex.exercise_id}" title="View Form & Anatomy Guide">Form</button>
                      </div>
                    </div>
                  `;
                }).join("")}
              </div>
              <div class="btn-row mt-12">
                <button class="primary-btn iron" data-start-tpl="${t.id}">Start Workout</button>
                <button class="ghost-btn" data-edit-tpl="${t.id}">Edit</button>
                <button class="ghost-btn" data-clone-tpl="${t.id}">Clone</button>
                <button class="danger-btn" data-del-tpl="${t.id}" style="margin-left:auto;">Delete</button>
              </div>
            </div>
          `).join("")}
        </div>
      `;
    } else {
      const groups = ["All", ...Array.from(new Set(state.exercises.map((e) => e.muscle_group)))];
      const shown = state.atlasGroup === "All"
        ? state.exercises
        : state.exercises.filter((e) => e.muscle_group === state.atlasGroup);

      container.innerHTML = `
        ${subNav}
        <div class="btn-row mb-16">
          ${groups.map((g) => `<button class="chip-btn iron ${state.atlasGroup === g ? "active" : ""}" data-agroup="${esc(g)}">${esc(g)}</button>`).join("")}
        </div>
        <div class="grid-cards">
          ${shown.map((ex) => `
            <div class="card stack" style="gap:10px;">
              <div class="row-between">
                <div class="row" style="gap:5px;">
                  <span class="badge iron">${esc(ex.muscle_group)}</span>
                  <span class="badge">${esc(ex.equipment)}</span>
                </div>
                <span class="badge food">${esc(ex.tempo || "2-0-1-0")}</span>
              </div>
              <h3 style="margin:0;font-size:17px;">${esc(ex.name)}</h3>
              ${window.Diagrams.isSafeCustomMedia(ex.custom_media) ? `
                <div class="atlas-thumb-custom">
                  <img src="${esc(ex.custom_media)}" alt="${esc(ex.name)} custom media" loading="lazy" />
                  <span class="atlas-thumb-tag">Custom Media</span>
                </div>
              ` : ex.demo_slug ? `
                <div class="atlas-thumb-pair">
                  <div class="atlas-thumb">
                    <img src="img/exercises/${esc(ex.demo_slug)}/0.jpg" alt="${esc(ex.name)} start" loading="lazy" />
                    <span class="atlas-thumb-tag">Start</span>
                  </div>
                  <div class="atlas-thumb">
                    <img src="img/exercises/${esc(ex.demo_slug)}/1.jpg" alt="${esc(ex.name)} peak" loading="lazy" />
                    <span class="atlas-thumb-tag">Peak</span>
                  </div>
                </div>
              ` : window.Diagrams.renderMovementSVG(ex.movement_pattern)}
              <div class="row" style="gap:6px;flex-wrap:wrap;">
                <span class="badge amber">${esc(ex.target_rir || "1–2 RIR")}</span>
                ${ex.is_unilateral ? `<span class="badge">Per Side</span>` : ""}
                ${ex.load_mode === "per_dumbbell" ? `<span class="badge">Each DB</span>` : ""}
              </div>
              <p class="subtitle" style="margin:0;">${esc((ex.posture_cues && ex.posture_cues[0]) || ex.notes)}</p>
              <div class="btn-row" style="margin-top:auto;">
                <button class="primary-btn iron" data-guide-ex="${ex.id}" style="flex:1;">Form &amp; Muscle Guide</button>
                <button class="ghost-btn" data-edit-ex="${ex.id}">Edit</button>
              </div>
            </div>
          `).join("")}
        </div>
      `;
    }

    wireResumeBanner(container);
    container.querySelectorAll("[data-gtab]").forEach((btn) => {
      btn.onclick = () => { state.gymTab = btn.dataset.gtab; renderGym(); };
    });
    document.getElementById("gymPostureQuickBtn").onclick = runSafe(startGuidedPostureReset);
    container.querySelectorAll("[data-agroup]").forEach((btn) => {
      btn.onclick = () => { state.atlasGroup = btn.dataset.agroup; renderGym(); };
    });
    container.querySelectorAll("[data-guide-ex]").forEach((btn) => {
      btn.onclick = runSafe(() => openExerciseGuide(Number(btn.dataset.guideEx)));
    });
    container.querySelectorAll("[data-edit-ex]").forEach((btn) => {
      btn.onclick = () => {
        const ex = state.exercises.find((e) => e.id === Number(btn.dataset.editEx));
        if (ex) openExerciseEditor(ex);
      };
    });
    container.querySelectorAll("[data-start-tpl]").forEach((btn) => {
      btn.onclick = runSafe(() => startLiveWorkout(Number(btn.dataset.startTpl)));
    });
    container.querySelectorAll("[data-edit-tpl]").forEach((btn) => {
      btn.onclick = () => {
        const tpl = state.templates.find((t) => t.id === Number(btn.dataset.editTpl));
        if (tpl) openTemplateEditor(tpl, false);
      };
    });
    container.querySelectorAll("[data-clone-tpl]").forEach((btn) => {
      btn.onclick = () => {
        const tpl = state.templates.find((t) => t.id === Number(btn.dataset.cloneTpl));
        if (tpl) openTemplateEditor(tpl, true);
      };
    });
    container.querySelectorAll("[data-del-tpl]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        if (!confirm("Delete this workout routine?")) return;
        await api(`/api/workouts/templates/${btn.dataset.delTpl}`, { method: "DELETE" });
        toast("Routine deleted");
        await renderActiveView();
      });
    });
  }

  async function openExerciseGuide(exerciseId, forcedVariant = null) {
    const all = await ensureExercisesLoaded();
    const ex = all.find((e) => e.id === exerciseId);
    if (!ex) return toast("Exercise guide not found");

    const variant = forcedVariant || localStorage.getItem("dfi_form_variant") || "atlas";
    localStorage.setItem("dfi_form_variant", variant);

    const rom = ex.rom_landmarks || {};
    const variantBar = `
      <div class="variant-bar">
        <span class="variant-bar-lbl">Layout</span>
        <div class="btn-row" style="gap:5px;">
          <button type="button" class="variant-btn ${variant === "atlas" ? "active" : ""}" data-fv="atlas">Full</button>
          <button type="button" class="variant-btn ${variant === "floor" ? "active" : ""}" data-fv="floor">Quick Floor</button>
          <button type="button" class="variant-btn ${variant === "split" ? "active" : ""}" data-fv="split">Split</button>
        </div>
      </div>
    `;

    const metaRow = `
      <div class="row-between mb-12">
        <div class="btn-row">
          <span class="badge iron">${esc(ex.muscle_group)}</span>
          <span class="badge">${esc(ex.equipment)}</span>
          ${ex.is_bodyweight ? `<span class="badge food">Bodyweight</span>` : `<span class="badge">+${ex.increment_kg} kg jump</span>`}
        </div>
        ${ex.easy_swap ? `<span class="subtitle"><strong>Easy Swap:</strong> ${esc(ex.easy_swap)}</span>` : ""}
      </div>
    `;

    const specsStrip = `
      <div class="specs-strip">
        <div class="spec-pill">
          <div class="spec-lbl">Tempo (Down · Pause · Up · Top)</div>
          <div class="spec-val">${esc(ex.tempo || "2-0-1-0")}</div>
        </div>
        <div class="spec-pill">
          <div class="spec-lbl">Target Effort</div>
          <div class="spec-val">${esc(ex.target_rir || "1–2 RIR")}</div>
        </div>
        <div class="spec-pill">
          <div class="spec-lbl">Load &amp; Logging Mode</div>
          <div class="spec-val">${esc(describeLoadMode(ex))}</div>
        </div>
      </div>
    `;

    const romStrip = (rom.stretch || rom.lockout) ? `
      <div class="rom-strip">
        <div><span class="spec-lbl">ROM — Stretch / Bottom</span><div>${esc(rom.stretch || "—")}</div></div>
        <div><span class="spec-lbl">ROM — Lockout / Peak</span><div>${esc(rom.lockout || "—")}</div></div>
      </div>
    ` : "";

    const cuesBox = `
      <div class="callout-box good">
        <h4>1. Setup &amp; Posture Checklist (Check Before Moving)</h4>
        <ul>${(ex.posture_cues || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
      </div>
    `;
    const stepsBox = `
      <div class="callout-box">
        <h4>2. Step-by-Step Execution &amp; Breathing</h4>
        <ol>${(ex.execution_steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
      </div>
    `;
    const mistakesBox = (ex.common_mistakes && ex.common_mistakes.length) ? `
      <div class="callout-box warn">
        <h4>3. Common Mistakes to Avoid</h4>
        <ul>${ex.common_mistakes.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>
      </div>
    ` : "";

    let body = "";
    if (variant === "floor") {
      const topCues = (ex.posture_cues || []).slice(0, 3);
      body = `
        ${variantBar}
        ${metaRow}
        <div class="gym-floor-grid">
          <div>${window.Diagrams.renderRealDemoHTML(ex)}</div>
          <div class="gym-floor-cues">
            <div class="btn-row">
              <span class="badge iron">Tempo ${esc(ex.tempo || "2-0-1-0")}</span>
              <span class="badge">${esc(ex.target_rir || "1–2 RIR")}</span>
              <span class="badge">${esc(describeLoadMode(ex))}</span>
            </div>
            ${topCues.map((c, idx) => `
              <div class="floor-cue-card">
                <span class="floor-cue-num">${idx + 1}</span>
                <span>${esc(c)}</span>
              </div>
            `).join("")}
            ${(rom.stretch) ? `<div class="subtitle"><strong>Bottom cue:</strong> ${esc(rom.stretch)}</div>` : ""}
            ${(ex.common_mistakes && ex.common_mistakes[0]) ? `
              <div class="callout-box warn" style="margin:0;">
                <h4>Watch Out</h4>
                <div style="font-size:13.5px;">${esc(ex.common_mistakes[0])}</div>
              </div>
            ` : ""}
          </div>
        </div>
      `;
    } else if (variant === "split") {
      body = `
        ${variantBar}
        ${metaRow}
        <div class="coach-split-grid">
          <div class="coach-split-left">
            ${window.Diagrams.renderRealDemoHTML(ex)}
            ${window.Diagrams.renderMuscleMapSVG(ex)}
          </div>
          <div class="stack" style="gap:10px;">
            ${specsStrip}
            ${romStrip}
            ${cuesBox}
            ${stepsBox}
            ${mistakesBox}
            ${window.Diagrams.renderMovementSVG(ex.movement_pattern, ex.name)}
          </div>
        </div>
      `;
    } else {
      body = `
        ${variantBar}
        ${metaRow}
        ${specsStrip}
        ${romStrip}
        ${window.Diagrams.renderRealDemoHTML(ex)}
        <div class="guide-grid">
          ${window.Diagrams.renderMovementSVG(ex.movement_pattern, ex.name)}
          ${window.Diagrams.renderMuscleMapSVG(ex)}
        </div>
        ${cuesBox}
        ${stepsBox}
        ${mistakesBox}
      `;
    }

    const footer = `
      <button class="ghost-btn" id="guideEditExBtn">Edit Exercise</button>
      <button class="primary-btn iron" id="closeExGuideBtn">Got It</button>
    `;
    openModal(`${ex.name} — Form & Anatomy Guide`, body, footer, true);
    document.getElementById("closeExGuideBtn").onclick = closeModal;
    document.getElementById("guideEditExBtn").onclick = () => openExerciseEditor(ex, { onCloseReturn: () => openExerciseGuide(ex.id) });
    document.querySelectorAll("[data-fv]").forEach((btn) => {
      btn.onclick = () => openExerciseGuide(exerciseId, btn.dataset.fv);
    });
  }

  /* ================= CREATE / EDIT EXERCISE MODAL ================= */
  function openExerciseEditor(existingEx = null, opts = {}) {
    const isEdit = !!existingEx;
    const ex = existingEx || {
      name: "",
      muscle_group: "Legs",
      equipment: "Dumbbell",
      metric_type: "weight_reps",
      load_mode: "per_dumbbell",
      is_bodyweight: false,
      is_unilateral: false,
      increment_kg: 2.5,
      tempo: "2-0-1-0",
      target_rir: "1–2 RIR",
      movement_pattern: "general",
      wger_primary: [10],
      wger_secondary: [8],
      stabilizers: [],
      rom_landmarks: { stretch: "", lockout: "" },
      posture_cues: [],
      execution_steps: [],
      common_mistakes: [],
      easy_swap: "",
      notes: "",
    };

    const primSet = new Set((ex.wger_primary || []).map(Number));
    const secSet = new Set((ex.wger_secondary || []).map(Number));
    const wgerIds = Object.keys(window.Diagrams.WGER_NAMES).map(Number);

    const body = `
      <div class="stack">
        <div class="grid-2">
          <div><label class="field-label">Exercise Name</label><input class="input" id="exName" value="${esc(ex.name)}" placeholder="e.g. Bulgarian Split Squat" /></div>
          <div><label class="field-label">Muscle Group</label><select class="select" id="exGroup">
            ${["Chest", "Back", "Shoulders", "Legs", "Arms", "Core", "Posture"].map((g) => `<option ${ex.muscle_group === g ? "selected" : ""}>${g}</option>`).join("")}
          </select></div>
        </div>

        <div class="grid-3">
          <div><label class="field-label">Equipment</label><select class="select" id="exEquip">
            ${EQUIPMENT_OPTIONS.map((eq) => `<option value="${eq}" ${ex.equipment === eq ? "selected" : ""}>${eq}</option>`).join("")}
          </select></div>
          <div><label class="field-label">Metric Type</label><select class="select" id="exMetric">
            ${Object.entries(METRIC_LABELS).map(([k, lbl]) => `<option value="${k}" ${ex.metric_type === k ? "selected" : ""}>${esc(lbl)}</option>`).join("")}
          </select></div>
          <div><label class="field-label">Load Mode</label><select class="select" id="exLoadMode">
            ${Object.entries(LOAD_MODE_LABELS).map(([k, lbl]) => `<option value="${k}" ${ex.load_mode === k ? "selected" : ""}>${esc(lbl)}</option>`).join("")}
          </select></div>
        </div>

        <div class="grid-4">
          <div><label class="field-label">Tempo</label><input class="input" id="exTempo" value="${esc(ex.tempo || "2-0-1-0")}" placeholder="3-1-1-0" /></div>
          <div><label class="field-label">Target Effort</label><input class="input" id="exRir" value="${esc(ex.target_rir || "1–2 RIR")}" placeholder="1–2 RIR" /></div>
          <div><label class="field-label">Jump (kg)</label><input class="input" type="number" step="0.5" min="0" id="exInc" value="${ex.increment_kg ?? 2.5}" /></div>
          <div class="stack" style="gap:4px;padding-top:14px;">
            <label class="row" style="gap:6px;font-size:12.5px;cursor:pointer;"><input type="checkbox" id="exBw" ${ex.is_bodyweight ? "checked" : ""} /> Bodyweight</label>
            <label class="row" style="gap:6px;font-size:12.5px;cursor:pointer;"><input type="checkbox" id="exUni" ${ex.is_unilateral ? "checked" : ""} /> Unilateral</label>
          </div>
        </div>

        <div>
          <label class="field-label">Upload Form Photo or GIF (max 5 MB)</label>
          ${isEdit ? `
            <div class="media-dropzone" id="exMediaDrop">
              <input type="file" id="exMediaInput" accept=".jpg,.jpeg,.png,.webp,.gif,image/jpeg,image/png,image/webp,image/gif" class="hidden" />
              <div style="font-size:13.5px;font-weight:600;">Drag &amp; drop a photo/GIF here, or click to browse</div>
              <div class="subtitle" style="margin-top:3px;">JPG, PNG, WebP, or GIF · max 5 MB · saved locally</div>
              <div id="exMediaPreview"></div>
            </div>
          ` : `
            <div class="callout-box" style="margin:0;padding:10px 12px;">
              <span class="subtitle">Save the exercise first to upload a custom photo or GIF.</span>
            </div>
          `}
        </div>

        <div>
          <label class="field-label">Movement Schematic Pattern (Live Preview)</label>
          <select class="select mb-12" id="exPattern">
            ${window.Diagrams.MOVEMENT_PATTERNS.map((p) => `<option value="${esc(p.id)}" ${ex.movement_pattern === p.id ? "selected" : ""}>${esc(p.label)}</option>`).join("")}
          </select>
          <div id="exPatternPreview">${window.Diagrams.renderMovementSVG(ex.movement_pattern || "general", ex.name)}</div>
        </div>

        <div>
          <label class="field-label">Wger Primary Muscles (Prime Movers — click to toggle)</label>
          <div class="wger-chip-grid" id="wgerPrimChips">
            ${wgerIds.map((id) => `<button type="button" class="chip-btn iron ${primSet.has(id) ? "active" : ""}" data-wp="${id}">${esc(window.Diagrams.WGER_NAMES[id])}</button>`).join("")}
          </div>
        </div>

        <div>
          <label class="field-label">Wger Secondary Muscles (Synergists — click to toggle)</label>
          <div class="wger-chip-grid" id="wgerSecChips">
            ${wgerIds.map((id) => `<button type="button" class="chip-btn amber ${secSet.has(id) ? "active" : ""}" data-ws="${id}">${esc(window.Diagrams.WGER_NAMES[id])}</button>`).join("")}
          </div>
        </div>

        <div class="grid-2">
          <div><label class="field-label">Isometric Stabilizers (comma separated)</label><input class="input" id="exStab" value="${esc((ex.stabilizers || []).join(", "))}" placeholder="Core, Lower Traps, Rotator Cuff" /></div>
          <div><label class="field-label">Easy Swap</label><input class="input" id="exSwap" value="${esc(ex.easy_swap || "")}" placeholder="e.g. Goblet Squat" /></div>
        </div>

        <div class="grid-2">
          <div><label class="field-label">ROM Stretch / Bottom Landmark</label><input class="input" id="exRomStretch" value="${esc(ex.rom_landmarks?.stretch || "")}" /></div>
          <div><label class="field-label">ROM Lockout / Peak Landmark</label><input class="input" id="exRomLockout" value="${esc(ex.rom_landmarks?.lockout || "")}" /></div>
        </div>

        <div><label class="field-label">Posture &amp; Setup Cues (one per line)</label><textarea class="textarea" id="exCues">${esc((ex.posture_cues || []).join("\n"))}</textarea></div>
        <div><label class="field-label">Execution Steps (one per line)</label><textarea class="textarea" id="exSteps">${esc((ex.execution_steps || []).join("\n"))}</textarea></div>
        <div><label class="field-label">Common Mistakes (one per line)</label><textarea class="textarea" id="exMistakes">${esc((ex.common_mistakes || []).join("\n"))}</textarea></div>
        <div><label class="field-label">Short Coach Note</label><input class="input" id="exNote" value="${esc(ex.notes || "")}" /></div>
      </div>
    `;

    const footer = `
      ${isEdit ? `<button class="danger-btn" id="exDelete">Delete Exercise</button>` : `<span></span>`}
      <div class="btn-row">
        <button class="ghost-btn" id="exCancel">Cancel</button>
        <button class="primary-btn iron" id="exSave">${isEdit ? "Save Changes" : "Create Exercise"}</button>
      </div>
    `;
    openModal(isEdit ? `Edit Exercise — ${ex.name}` : "New Exercise", body, footer, true, {
      onCloseReturn: opts.onCloseReturn || null,
    });

    const patSel = document.getElementById("exPattern");
    const patPrev = document.getElementById("exPatternPreview");
    patSel.onchange = () => {
      patPrev.innerHTML = window.Diagrams.renderMovementSVG(patSel.value, document.getElementById("exName").value.trim());
    };

    document.querySelectorAll("[data-wp]").forEach((btn) => {
      btn.onclick = () => {
        const id = Number(btn.dataset.wp);
        if (primSet.has(id)) primSet.delete(id);
        else {
          primSet.add(id);
          secSet.delete(id);
          document.querySelector(`[data-ws="${id}"]`)?.classList.remove("active");
        }
        btn.classList.toggle("active", primSet.has(id));
      };
    });
    document.querySelectorAll("[data-ws]").forEach((btn) => {
      btn.onclick = () => {
        const id = Number(btn.dataset.ws);
        if (secSet.has(id)) secSet.delete(id);
        else {
          secSet.add(id);
          primSet.delete(id);
          document.querySelector(`[data-wp="${id}"]`)?.classList.remove("active");
        }
        btn.classList.toggle("active", secSet.has(id));
      };
    });

    document.getElementById("exCancel").onclick = closeModal;
    if (isEdit) {
      let currentCustomMedia = ex.custom_media || "";
      const dropEl = document.getElementById("exMediaDrop");
      const fileInp = document.getElementById("exMediaInput");
      const prevWrap = document.getElementById("exMediaPreview");

      const paintMediaPreview = () => {
        if (!prevWrap) return;
        if (!currentCustomMedia) {
          prevWrap.innerHTML = "";
          return;
        }
        prevWrap.innerHTML = `
          <div class="media-preview-row" id="exMediaPrevRow">
            <img class="media-preview-thumb" src="${esc(currentCustomMedia)}" alt="Custom media preview" />
            <div style="flex:1;min-width:0;">
              <span class="badge custom-media-badge">Custom Media</span>
              <div class="subtitle" style="margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(currentCustomMedia)}</div>
            </div>
            <button type="button" class="danger-btn" id="exMediaRemoveBtn">Remove</button>
          </div>
        `;
        document.getElementById("exMediaPrevRow").onclick = (ev) => ev.stopPropagation();
        document.getElementById("exMediaRemoveBtn").onclick = runSafe(async (ev) => {
          ev.stopPropagation();
          await api(`/api/exercises/${ex.id}/media`, { method: "DELETE" });
          currentCustomMedia = "";
          ex.custom_media = "";
          paintMediaPreview();
          await ensureExercisesLoaded(true);
          toast("Custom media removed");
        });
      };

      const uploadFile = (file) => {
        if (!file) return;
        const lower = (file.name || "").toLowerCase();
        if (!ALLOWED_MEDIA_EXTS.some((ext) => lower.endsWith(ext))) {
          return toast("Unsupported file type. Use JPG, PNG, WebP, or GIF.");
        }
        if (file.size > MAX_MEDIA_BYTES) {
          return toast("File exceeds 5 MB limit.");
        }
        const statusEl = prevWrap ? prevWrap.querySelector(".media-upload-status") : null;
        if (dropEl) dropEl.classList.add("is-loading");
        if (prevWrap) {
          const uploadingNote = document.createElement("div");
          uploadingNote.className = "subtitle media-upload-status";
          uploadingNote.textContent = "Uploading media…";
          prevWrap.appendChild(uploadingNote);
        }
        const clearUploading = () => {
          if (dropEl) dropEl.classList.remove("is-loading");
          prevWrap?.querySelectorAll(".media-upload-status").forEach((n) => n.remove());
          if (statusEl) statusEl.remove();
        };
        const reader = new FileReader();
        reader.onerror = () => {
          clearUploading();
          toast("Could not read selected image file.");
        };
        reader.onload = async () => {
          try {
            const dataUrl = String(reader.result || "");
            const res = await api(`/api/exercises/${ex.id}/media`, {
              method: "POST",
              body: JSON.stringify({ filename: file.name, data_url: dataUrl }),
            });
            currentCustomMedia = res.custom_media || "";
            ex.custom_media = currentCustomMedia;
            paintMediaPreview();
            await ensureExercisesLoaded(true);
            toast("Custom media uploaded ✓");
          } catch (err) {
            console.error(err);
            toast(err?.message || "Upload failed");
          } finally {
            clearUploading();
          }
        };
        reader.readAsDataURL(file);
      };

      paintMediaPreview();
      if (dropEl && fileInp) {
        dropEl.onclick = () => fileInp.click();
        fileInp.onchange = () => {
          if (fileInp.files && fileInp.files[0]) uploadFile(fileInp.files[0]);
          fileInp.value = "";
        };
        dropEl.ondragover = (ev) => { ev.preventDefault(); dropEl.classList.add("dragover"); };
        dropEl.ondragleave = () => dropEl.classList.remove("dragover");
        dropEl.ondrop = (ev) => {
          ev.preventDefault();
          dropEl.classList.remove("dragover");
          const file = ev.dataTransfer?.files?.[0];
          if (file) uploadFile(file);
        };
      }

      document.getElementById("exDelete").onclick = runSafe(async () => {
        if (!confirm(`Delete "${ex.name}" from your exercise library?\n\nWarning: this also removes any logged sets for "${ex.name}" in workout history and drops it from saved templates.`)) return;
        await api(`/api/exercises/${ex.id}`, { method: "DELETE" });
        await ensureExercisesLoaded(true);
        closeModal(true, { skipReturn: true });
        toast(`Deleted ${ex.name}`);
        await renderActiveView();
      });
    }

    document.getElementById("exSave").onclick = runSafe((e) =>
      withButtonLock(e.currentTarget, async () => {
        const name = document.getElementById("exName").value.trim();
        if (!name) return toast("Exercise name is required");
        const splitLines = (id) => document.getElementById(id).value.split("\n").map((s) => s.trim()).filter(Boolean);
        const payload = {
          name,
          muscle_group: document.getElementById("exGroup").value,
          equipment: document.getElementById("exEquip").value,
          metric_type: document.getElementById("exMetric").value,
          load_mode: document.getElementById("exLoadMode").value,
          tempo: document.getElementById("exTempo").value.trim() || "2-0-1-0",
          target_rir: document.getElementById("exRir").value.trim() || "1–2 RIR",
          increment_kg: Math.max(0, Number(document.getElementById("exInc").value || 0)),
          is_bodyweight: document.getElementById("exBw").checked,
          is_unilateral: document.getElementById("exUni").checked,
          movement_pattern: document.getElementById("exPattern").value,
          wger_primary: Array.from(primSet),
          wger_secondary: Array.from(secSet),
          stabilizers: document.getElementById("exStab").value.split(",").map((s) => s.trim()).filter(Boolean),
          easy_swap: document.getElementById("exSwap").value.trim(),
          rom_landmarks: {
            stretch: document.getElementById("exRomStretch").value.trim(),
            lockout: document.getElementById("exRomLockout").value.trim(),
          },
          posture_cues: splitLines("exCues"),
          execution_steps: splitLines("exSteps"),
          common_mistakes: splitLines("exMistakes"),
          notes: document.getElementById("exNote").value.trim(),
        };
        await api(isEdit ? `/api/exercises/${ex.id}` : "/api/exercises", {
          method: isEdit ? "PUT" : "POST",
          body: JSON.stringify(payload),
        });
        await ensureExercisesLoaded(true);
        closeModal();
        toast(isEdit ? `Updated ${name}` : `Added ${name}`);
        await renderActiveView();
      })
    );
  }

  /* ================= CREATE / EDIT / CLONE ROUTINE MODAL ================= */
  function openTemplateEditor(existingTpl = null, isClone = false) {
    const isEdit = !!existingTpl && !isClone;
    const items = existingTpl
      ? existingTpl.exercises.map((e) => ({
          exercise_id: e.exercise_id,
          target_sets: e.target_sets || 3,
          rep_min: e.rep_min || 8,
          rep_max: e.rep_max || 12,
          rest_sec: e.rest_sec || 90,
          note: e.note || "",
        }))
      : [];

    const initialName = existingTpl
      ? (isClone ? `${existingTpl.name} (Copy)` : existingTpl.name)
      : "";

    const body = `
      <div class="stack">
        <div><label class="field-label">Routine Name</label><input class="input" id="tplName" value="${esc(initialName)}" placeholder="e.g. Upper Body A" /></div>
        <div class="grid-3">
          <div><label class="field-label">Day Hint</label><input class="input" id="tplDay" value="${esc(existingTpl?.day_hint || "")}" placeholder="e.g. Mon / Thu" /></div>
          <div><label class="field-label">Est. Minutes</label><input class="input" type="number" min="5" id="tplMin" value="${existingTpl?.est_minutes || 45}" /></div>
          <div><label class="field-label">Focus</label><input class="input" id="tplFocus" value="${esc(existingTpl?.focus || "")}" placeholder="Strength & posture" /></div>
        </div>

        <div>
          <label class="field-label">Exercises Order &amp; Targets (Sets · Rep Min · Rep Max · Rest s)</label>
          <div class="stack" id="tplItemsList" style="gap:7px;"></div>
          <div class="row mt-12">
            <select class="select" id="tplAddExSelect" style="flex:1;">
              ${state.exercises.map((e) => `<option value="${e.id}">${esc(e.name)} (${esc(e.muscle_group)} · ${esc(e.equipment)})</option>`).join("")}
            </select>
            <button type="button" class="primary-btn iron" id="tplAddExBtn">+ Add Exercise</button>
          </div>
        </div>
      </div>
    `;
    const footer = `
      <button class="ghost-btn" id="tplCancel">Cancel</button>
      <button class="primary-btn iron" id="tplSave">${isEdit ? "Save Changes" : (isClone ? "Create Cloned Routine" : "Create Routine")}</button>
    `;
    openModal(isEdit ? `Edit Routine — ${existingTpl.name}` : (isClone ? "Clone Workout Routine" : "New Workout Routine"), body, footer, true);

    const exMap = new Map(state.exercises.map((e) => [e.id, e]));

    function drawItems() {
      const listEl = document.getElementById("tplItemsList");
      if (!items.length) {
        listEl.innerHTML = `<div class="subtitle" style="padding:10px;border:1px dashed var(--border);border-radius:8px;">No exercises added yet — choose one below and click "+ Add Exercise".</div>`;
        return;
      }
      listEl.innerHTML = items.map((it, idx) => {
        const ex = exMap.get(it.exercise_id) || { name: `Exercise #${it.exercise_id}`, metric_type: "weight_reps" };
        const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
        return `
          <div class="tpl-builder-row">
            <div style="min-width:0;">
              <strong style="font-size:13.5px;">${idx + 1}. ${esc(ex.name)}</strong>
              <div class="subtitle" style="font-size:11px;">${isTimed ? "Targets in seconds" : "Targets in reps"}</div>
            </div>
            <input class="input" type="number" min="1" title="Sets" data-ti="${idx}" data-tf="target_sets" value="${it.target_sets}" style="padding:5px 6px;" />
            <input class="input" type="number" min="1" title="${isTimed ? "Min sec" : "Min reps"}" data-ti="${idx}" data-tf="rep_min" value="${it.rep_min}" style="padding:5px 6px;" />
            <input class="input" type="number" min="1" title="${isTimed ? "Max sec" : "Max reps"}" data-ti="${idx}" data-tf="rep_max" value="${it.rep_max}" style="padding:5px 6px;" />
            <input class="input" type="number" min="15" step="15" title="Rest (s)" data-ti="${idx}" data-tf="rest_sec" value="${it.rest_sec}" style="padding:5px 6px;" />
            <div class="row" style="gap:4px;">
              <button type="button" class="icon-btn sm" data-tmove="${idx}:-1" ${idx === 0 ? "disabled" : ""} title="Move up" aria-label="Move ${esc(ex.name)} up">↑</button>
              <button type="button" class="icon-btn sm" data-tmove="${idx}:1" ${idx === items.length - 1 ? "disabled" : ""} title="Move down" aria-label="Move ${esc(ex.name)} down">↓</button>
              <button type="button" class="icon-btn sm" data-tdel="${idx}" title="Remove" aria-label="Remove ${esc(ex.name)}">✕</button>
            </div>
          </div>
        `;
      }).join("");

      listEl.querySelectorAll("[data-ti]").forEach((inp) => {
        inp.onchange = () => {
          items[Number(inp.dataset.ti)][inp.dataset.tf] = Number(inp.value || 1);
        };
      });
      listEl.querySelectorAll("[data-tmove]").forEach((btn) => {
        btn.onclick = () => {
          const [idx, dir] = btn.dataset.tmove.split(":").map(Number);
          const swap = idx + dir;
          if (swap < 0 || swap >= items.length) return;
          [items[idx], items[swap]] = [items[swap], items[idx]];
          drawItems();
        };
      });
      listEl.querySelectorAll("[data-tdel]").forEach((btn) => {
        btn.onclick = () => {
          items.splice(Number(btn.dataset.tdel), 1);
          drawItems();
        };
      });
    }

    drawItems();

    document.getElementById("tplAddExBtn").onclick = () => {
      const eid = Number(document.getElementById("tplAddExSelect").value);
      const ex = exMap.get(eid);
      const isTimed = ex && (ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec");
      items.push({
        exercise_id: eid,
        target_sets: 3,
        rep_min: isTimed ? 30 : 8,
        rep_max: isTimed ? 45 : 12,
        rest_sec: isTimed ? 45 : 90,
        note: "",
      });
      drawItems();
    };

    document.getElementById("tplCancel").onclick = closeModal;
    document.getElementById("tplSave").onclick = runSafe((e) =>
      withButtonLock(e.currentTarget, async () => {
        const name = document.getElementById("tplName").value.trim();
        if (!name || !items.length) return toast("Enter a routine name and add at least 1 exercise");
        const payload = {
          name,
          day_hint: document.getElementById("tplDay").value.trim(),
          est_minutes: Number(document.getElementById("tplMin").value || 45),
          focus: document.getElementById("tplFocus").value.trim(),
          exercises: items,
        };
        await api(isEdit ? `/api/workouts/templates/${existingTpl.id}` : "/api/workouts/templates", {
          method: isEdit ? "PUT" : "POST",
          body: JSON.stringify(payload),
        });
        closeModal();
        toast(isEdit ? "Routine updated" : "Routine created");
        await renderActiveView();
      })
    );
  }

  /* ================= LIVE WORKOUT LOGGER ================= */
  async function startLiveWorkout(templateId) {
    if (state.liveWorkout && state.liveWorkout.template_id !== templateId) {
      if (!confirm(`You have an active draft for "${state.liveWorkout.name}". Replace it with this new workout?`)) {
        return;
      }
    }
    // Always re-fetch fresh templates & exercises so suggestions and edits are current
    const [tplRes, exRes] = await Promise.all([api("/api/workouts/templates"), api("/api/exercises")]);
    state.templates = tplRes.templates;
    state.exercises = exRes.exercises;

    const tpl = state.templates.find((t) => t.id === templateId);
    if (!tpl) return toast("Workout routine not found");

    state.liveWorkout = {
      template_id: tpl.id,
      name: tpl.name,
      started_at: Date.now(),
      notes: "",
      exercises: tpl.exercises.map((ex) => {
        const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
        const defaultW = isTimed ? 0 : (ex.suggestion?.suggested_weight ?? (ex.last_sets?.[0]?.weight_kg || 0));
        const defaultR = ex.suggestion?.suggested_reps ?? ex.rep_min;
        const sets = [];
        for (let i = 0; i < (ex.target_sets || 3); i++) {
          sets.push({
            set_type: "working",
            weight_kg: defaultW,
            reps: defaultR,
            rpe: "",
            done: false,
            touched: false,
          });
        }
        return { ...ex, showPlates: false, sets };
      }),
    };

    saveWorkoutDraft();
    openWorkoutModalUI();
  }

  function resumeLiveWorkout() {
    if (!state.liveWorkout) return;
    openWorkoutModalUI();
  }

  function openWorkoutModalUI() {
    const lw = state.liveWorkout;
    if (!lw) return;
    const lwModal = document.getElementById("workoutModal");
    if (lwModal.classList.contains("hidden") && document.activeElement instanceof HTMLElement) {
      _workoutPrevFocus = document.activeElement;
    }
    document.getElementById("lwTitle").textContent = lw.name;
    document.getElementById("lwSubtitle").textContent = "Pre-filled from your last session & progression targets · Draft auto-saves locally";
    document.getElementById("lwNotes").value = lw.notes || "";
    renderLiveWorkoutBody();
    lwModal.classList.remove("hidden");
    startElapsedClock();
  }

  function restoreWorkoutFocus() {
    if (_workoutPrevFocus && document.body.contains(_workoutPrevFocus)) {
      try { _workoutPrevFocus.focus(); } catch (_) {}
    }
    _workoutPrevFocus = null;
  }

  function startElapsedClock() {
    clearInterval(state.elapsedTimerId);
    const paint = () => {
      const el = document.getElementById("lwElapsed");
      if (!el || !state.liveWorkout) return;
      const secs = Math.max(0, Math.floor((Date.now() - state.liveWorkout.started_at) / 1000));
      const mins = Math.floor(secs / 60);
      const rem = secs % 60;
      el.textContent = `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
    };
    paint();
    state.elapsedTimerId = setInterval(paint, 1000);
  }

  function stopElapsedClock() {
    clearInterval(state.elapsedTimerId);
  }

  function formatLastSetsHint(ex) {
    if (!ex.last_sets || !ex.last_sets.length) return "Previous: first session";
    const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
    const parts = ex.last_sets.map((s) =>
      isTimed ? `${s.reps}s` : `${s.weight_kg > 0 ? s.weight_kg : "BW"}×${s.reps}${s.rpe ? ` @${s.rpe}` : ""}`
    );
    return `Last (${ex.last_date || "prev"}): ${parts.join(", ")}`;
  }

  function renderPlateBoxInner(ex) {
    if (!ex.showPlates || ex.load_mode !== "barbell_20kg") return "";
    const topWorkW = Math.max(0, ...ex.sets.filter((s) => s.set_type === "working").map((s) => Number(s.weight_kg || 0)));
    const plateData = calculateBarbellPlatesClient(topWorkW, 20);
    return `
      <div class="plate-box">
        <div><strong>${formatWeight(plateData.total)}</strong> = 20kg bar + <strong>${plateData.perSide} kg / side</strong></div>
        <div class="plate-chips">
          ${plateData.plates.length
            ? plateData.plates.map((p) => `<span class="plate-chip ${p <= 2.5 ? "small" : ""}">${p}</span>`).join("")
            : `<span class="subtitle">Empty 20kg barbell</span>`}
          ${plateData.remainder > 0 ? `<span class="subtitle">(±${plateData.remainder}kg)</span>` : ""}
        </div>
      </div>
    `;
  }

  function renderLiveWorkoutBody() {
    const lw = state.liveWorkout;
    const body = document.getElementById("lwBody");
    const prevScroll = body.scrollTop;
    body.innerHTML = lw.exercises.map((ex, ei) => {
      const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
      const hideWeight = isTimed && ex.is_bodyweight && ex.load_mode === "bodyweight";
      const weightHeader = ex.load_mode === "per_dumbbell"
        ? "Weight (each DB)"
        : ex.load_mode === "barbell_20kg"
          ? "Total kg (20kg bar)"
          : ex.load_mode === "bodyweight"
            ? "Added kg (0=BW)"
            : "Weight (kg)";
      const repsHeader = ex.metric_type === "per_side_sec"
        ? "Seconds (per side)"
        : isTimed
          ? "Seconds"
          : ex.is_unilateral
            ? "Reps (per side)"
            : "Reps";

      return `
        <div class="lw-ex-card" data-ex-card="${ei}">
          <div class="row-between">
            <div>
              <div class="lw-ex-title">
                ${esc(ex.exercise_name)}
                <span class="subtitle" style="font-weight:400;">· ${ex.target_sets}×${ex.rep_min}–${ex.rep_max}${isTimed ? "s" : ""}</span>
              </div>
              <div class="row" style="gap:5px;flex-wrap:wrap;margin-top:4px;">
                <span class="badge">${esc(ex.tempo || "2-0-1-0")}</span>
                <span class="badge amber">${esc(ex.target_rir || "1–2 RIR")}</span>
                ${ex.load_mode === "per_dumbbell" ? `<span class="badge iron">each DB</span>` : ""}
                ${ex.is_unilateral ? `<span class="badge iron">per side</span>` : ""}
              </div>
              <div class="lw-prev-hint">${esc(formatLastSetsHint(ex))}</div>
            </div>
            <div class="btn-row">
              <button type="button" class="chip-btn active" data-lw-guide="${ex.exercise_id}">? Form</button>
              ${!hideWeight ? `<button type="button" class="chip-btn" data-add-warmup="${ei}" title="Insert smart warm-up ramp">+ Warm-Up</button>` : ""}
              ${ex.load_mode === "barbell_20kg" ? `<button type="button" class="chip-btn iron ${ex.showPlates ? "active" : ""}" data-toggle-plates="${ei}" title="20kg barbell plate calculator">Plates</button>` : ""}
              <button type="button" class="chip-btn" data-swap-ex="${ei}" title="Swap exercise mid-session">Swap</button>
              <button type="button" class="chip-btn" data-add-set="${ei}">+ Set</button>
            </div>
          </div>

          ${ex.suggestion?.summary ? `<div class="lw-suggestion">${esc(ex.suggestion.summary)}</div>` : ""}
          ${ex.notes ? `<div class="subtitle" style="margin:4px 0 8px;">Note: ${esc(ex.notes)}</div>` : ""}

          <div data-plate-slot="${ei}">${renderPlateBoxInner(ex)}</div>

          <div class="set-row set-row-head ${hideWeight ? "timed-only" : ""}">
            <span>#</span>
            <span>Type</span>
            ${hideWeight ? "" : `<span>${esc(weightHeader)}</span>`}
            <span>${esc(repsHeader)}</span>
            <span>RPE</span>
            <span>✓</span>
            <span></span>
          </div>

          ${ex.sets.map((s, si) => `
            <div class="set-row ${hideWeight ? "timed-only" : ""}">
              <div class="set-row-top">
                <span class="subtitle" style="font-weight:700;">${si + 1}</span>
                <select class="select" data-f="set_type" data-ei="${ei}" data-si="${si}" aria-label="Set ${si + 1} type" style="padding:5px 6px;font-size:12px;">
                  <option value="working" ${s.set_type === "working" ? "selected" : ""}>Work</option>
                  <option value="warmup" ${s.set_type === "warmup" ? "selected" : ""}>Warm</option>
                  <option value="amrap" ${s.set_type === "amrap" ? "selected" : ""}>AMRAP</option>
                </select>
                <button type="button" class="set-done-btn ${s.done ? "done" : ""}" data-toggle-done="${ei}:${si}" aria-label="Mark set ${si + 1} ${s.done ? "incomplete" : "done"}">${s.done ? "✓" : "·"}</button>
                <button type="button" class="icon-btn sm set-del-btn" data-del-set="${ei}:${si}" title="Remove set" aria-label="Remove set ${si + 1}">✕</button>
              </div>
              <div class="set-row-metrics ${hideWeight ? "timed-only" : ""}">
                ${hideWeight ? "" : `
                  <div class="weight-stepper">
                    <button type="button" class="weight-bump-btn" data-bump-w="${ei}:${si}:-2.5" title="Decrease by 2.5 kg" aria-label="Decrease weight by 2.5 kg">-2.5</button>
                    <input class="input" type="number" step="0.5" min="0" data-f="weight_kg" data-ei="${ei}" data-si="${si}" value="${s.weight_kg}" aria-label="${esc(weightHeader)}" />
                    <button type="button" class="weight-bump-btn" data-bump-w="${ei}:${si}:2.5" title="Increase by 2.5 kg" aria-label="Increase weight by 2.5 kg">+2.5</button>
                  </div>
                `}
                <input class="input" type="number" min="0" data-f="reps" data-ei="${ei}" data-si="${si}" value="${s.reps}" aria-label="${esc(repsHeader)}" placeholder="${isTimed ? "sec" : "reps"}" style="padding:6px 8px;" />
                <input class="input" type="number" step="0.5" min="5" max="10" placeholder="RPE" data-f="rpe" data-ei="${ei}" data-si="${si}" value="${s.rpe}" aria-label="Set ${si + 1} RPE" style="padding:6px 6px;" />
              </div>
            </div>
          `).join("")}
        </div>
      `;
    }).join("");

    body.scrollTop = prevScroll;
    body.querySelectorAll("[data-lw-guide]").forEach((btn) => {
      btn.onclick = runSafe(() => openExerciseGuide(Number(btn.dataset.lwGuide)));
    });
    body.querySelectorAll("[data-bump-w]").forEach((btn) => {
      btn.onclick = () => {
        const [eiStr, siStr, deltaStr] = btn.dataset.bumpW.split(":");
        const ei = Number(eiStr);
        const si = Number(siStr);
        const delta = Number(deltaStr);
        const ex = lw.exercises[ei];
        const setObj = ex.sets[si];
        const nextW = Math.max(0, Math.round((Number(setObj.weight_kg || 0) + delta) * 100) / 100);
        setObj.weight_kg = nextW;
        setObj.touched = true;
        saveWorkoutDraft();
        const inp = body.querySelector(`input[data-f="weight_kg"][data-ei="${ei}"][data-si="${si}"]`);
        if (inp) inp.value = nextW;
        const slot = body.querySelector(`[data-plate-slot="${ei}"]`);
        if (slot && ex.showPlates) {
          slot.innerHTML = renderPlateBoxInner(ex);
        }
      };
    });
    body.querySelectorAll("[data-f]").forEach((inp) => {
      inp.oninput = () => {
        const ei = Number(inp.dataset.ei);
        const si = Number(inp.dataset.si);
        const f = inp.dataset.f;
        const ex = lw.exercises[ei];
        const setObj = ex.sets[si];
        setObj[f] = f === "set_type" || f === "rpe" ? inp.value : Number(inp.value || 0);
        setObj.touched = true;
        saveWorkoutDraft();
        if (f === "weight_kg" && ex.showPlates) {
          const slot = body.querySelector(`[data-plate-slot="${ei}"]`);
          if (slot) slot.innerHTML = renderPlateBoxInner(ex);
        }
      };
      inp.onkeydown = (e) => {
        if (e.key !== "Enter") return;
        const ei = Number(inp.dataset.ei);
        const si = Number(inp.dataset.si);
        const f = inp.dataset.f;
        if (f === "weight_kg") {
          e.preventDefault();
          const repsInp = body.querySelector(`input[data-f="reps"][data-ei="${ei}"][data-si="${si}"]`);
          if (repsInp) {
            repsInp.focus();
            repsInp.select?.();
          }
        } else if (f === "reps") {
          e.preventDefault();
          const s = lw.exercises[ei].sets[si];
          s.done = !s.done;
          saveWorkoutDraft();
          if (s.done && s.set_type === "working") {
            startRestTimer(lw.exercises[ei].rest_sec || 90);
          }
          // Compute next row target (next set in same exercise, or first set in next exercise)
          let nextEi = ei;
          let nextSi = si + 1;
          if (nextSi >= lw.exercises[ei].sets.length) {
            nextEi = ei + 1;
            nextSi = 0;
          }
          renderLiveWorkoutBody();
          if (nextEi < lw.exercises.length && lw.exercises[nextEi].sets.length > 0) {
            const nextWeight = body.querySelector(`input[data-f="weight_kg"][data-ei="${nextEi}"][data-si="${nextSi}"]`);
            const nextReps = body.querySelector(`input[data-f="reps"][data-ei="${nextEi}"][data-si="${nextSi}"]`);
            const target = nextWeight || nextReps;
            if (target) {
              target.focus();
              target.select?.();
            }
          }
        }
      };
    });
    body.querySelectorAll("[data-add-set]").forEach((btn) => {
      btn.onclick = () => {
        const ex = lw.exercises[Number(btn.dataset.addSet)];
        const last = ex.sets[ex.sets.length - 1] || { weight_kg: 0, reps: ex.rep_min };
        ex.sets.push({ set_type: "working", weight_kg: last.weight_kg, reps: last.reps, rpe: "", done: false, touched: false });
        saveWorkoutDraft();
        renderLiveWorkoutBody();
      };
    });
    body.querySelectorAll("[data-del-set]").forEach((btn) => {
      btn.onclick = () => {
        const [ei, si] = btn.dataset.delSet.split(":").map(Number);
        lw.exercises[ei].sets.splice(si, 1);
        saveWorkoutDraft();
        renderLiveWorkoutBody();
      };
    });
    body.querySelectorAll("[data-add-warmup]").forEach((btn) => {
      btn.onclick = () => {
        const ex = lw.exercises[Number(btn.dataset.addWarmup)];
        const workingWeights = ex.sets.filter((s) => s.set_type === "working").map((s) => Number(s.weight_kg || 0));
        const topW = workingWeights.length ? Math.max(...workingWeights) : 0;
        const ramp = calculateWarmupSetsClient(topW, ex.load_mode);
        if (!ramp.length) {
          toast("Set a working weight first (≥35kg barbell or ≥10kg DB) to auto-build warm-up sets");
          return;
        }
        const newSets = ramp.map((w) => ({
          set_type: "warmup",
          weight_kg: w.weight_kg,
          reps: w.reps,
          rpe: "",
          done: false,
          touched: false,
        }));
        ex.sets = [...newSets, ...ex.sets];
        saveWorkoutDraft();
        renderLiveWorkoutBody();
        toast(`Inserted ${newSets.length} warm-up ramp sets for ${formatWeight(topW)}`);
      };
    });
    body.querySelectorAll("[data-toggle-plates]").forEach((btn) => {
      btn.onclick = () => {
        const ex = lw.exercises[Number(btn.dataset.togglePlates)];
        ex.showPlates = !ex.showPlates;
        saveWorkoutDraft();
        renderLiveWorkoutBody();
      };
    });
    body.querySelectorAll("[data-swap-ex]").forEach((btn) => {
      btn.onclick = runSafe(() => openSwapExerciseModal(Number(btn.dataset.swapEx)));
    });
    body.querySelectorAll("[data-toggle-done]").forEach((btn) => {
      btn.onclick = () => {
        const [ei, si] = btn.dataset.toggleDone.split(":").map(Number);
        const s = lw.exercises[ei].sets[si];
        s.done = !s.done;
        saveWorkoutDraft();
        if (s.done && s.set_type === "working") {
          startRestTimer(lw.exercises[ei].rest_sec || 90);
        }
        renderLiveWorkoutBody();
      };
    });
  }

  async function openSwapExerciseModal(exIdx) {
    const lw = state.liveWorkout;
    if (!lw || !lw.exercises[exIdx]) return;
    const cur = lw.exercises[exIdx];
    const all = await ensureExercisesLoaded();
    const swapText = (cur.easy_swap || "").toLowerCase();

    // Rank suggested swaps matching easy_swap or same muscle group first
    const sorted = [...all]
      .filter((e) => e.id !== cur.exercise_id)
      .sort((a, b) => {
        const aMatch = swapText && swapText.includes(a.name.toLowerCase()) ? 0 : (a.muscle_group === cur.muscle_group ? 1 : 2);
        const bMatch = swapText && swapText.includes(b.name.toLowerCase()) ? 0 : (b.muscle_group === cur.muscle_group ? 1 : 2);
        return aMatch - bMatch || a.name.localeCompare(b.name);
      });

    openModal(
      `Swap "${cur.exercise_name}"`,
      `
        <div class="stack">
          ${cur.easy_swap ? `<div class="callout-box good" style="margin:0;"><strong>Recommended Easy Swap:</strong> ${esc(cur.easy_swap)}</div>` : ""}
          <div>
            <label class="field-label">Pick Replacement Exercise</label>
            <select class="select" id="swapExSelect">
              ${sorted.map((e) => `<option value="${e.id}">${esc(e.name)} (${esc(e.muscle_group)} · ${esc(e.equipment)})</option>`).join("")}
            </select>
          </div>
        </div>
      `,
      `<button class="ghost-btn" id="swapCancel">Cancel</button><button class="primary-btn iron" id="swapConfirm">Swap Exercise</button>`
    );
    document.getElementById("swapCancel").onclick = closeModal;
    document.getElementById("swapConfirm").onclick = () => {
      const newId = Number(document.getElementById("swapExSelect").value);
      const nextEx = all.find((e) => e.id === newId);
      if (!nextEx) return;
      const isTimed = nextEx.metric_type === "timed_sec" || nextEx.metric_type === "per_side_sec";
      lw.exercises[exIdx] = {
        ...cur,
        exercise_id: nextEx.id,
        exercise_name: nextEx.name,
        muscle_group: nextEx.muscle_group,
        equipment: nextEx.equipment,
        is_bodyweight: nextEx.is_bodyweight,
        increment_kg: nextEx.increment_kg,
        movement_pattern: nextEx.movement_pattern,
        easy_swap: nextEx.easy_swap,
        demo_slug: nextEx.demo_slug,
        tempo: nextEx.tempo,
        target_rir: nextEx.target_rir,
        metric_type: nextEx.metric_type,
        load_mode: nextEx.load_mode,
        is_unilateral: nextEx.is_unilateral,
        last_sets: [],
        last_date: null,
        showPlates: false,
        suggestion: { summary: `Swapped in mid-session — log comfortable working sets for ${cur.target_sets}×${cur.rep_min}–${cur.rep_max}${isTimed ? "s" : ""}.` },
        sets: Array.from({ length: cur.target_sets || 3 }, () => ({
          set_type: "working",
          weight_kg: 0,
          reps: isTimed ? 30 : cur.rep_min,
          rpe: "",
          done: false,
          touched: false,
        })),
      };
      saveWorkoutDraft();
      closeModal();
      renderLiveWorkoutBody();
      toast(`Swapped to ${nextEx.name}`);
    };
  }

  function startRestTimer(seconds) {
    clearInterval(state.restTimerId);
    state.restEndTime = Date.now() + seconds * 1000;
    const box = document.getElementById("restTimer");
    const disp = document.getElementById("restTimerDisplay");
    box.classList.remove("hidden");
    const draw = () => {
      const rem = Math.max(0, Math.ceil((state.restEndTime - Date.now()) / 1000));
      const m = String(Math.floor(rem / 60)).padStart(2, "0");
      const s = String(rem % 60).padStart(2, "0");
      disp.textContent = `${m}:${s}`;
      document.title = rem > 0 ? `${m}:${s} · Rest — Fuel & Iron` : _BASE_TITLE;
      if (rem <= 0) {
        clearInterval(state.restTimerId);
        box.classList.add("hidden");
        document.title = _BASE_TITLE;
        playBeep(3);
        try { navigator.vibrate?.([120, 60, 120]); } catch (_) {}
        toast("Rest done — next set!");
      }
    };
    draw();
    state.restTimerId = setInterval(draw, 250);
  }

  function adjustRestTimer(deltaSec) {
    if (!state.restEndTime) return;
    state.restEndTime = Math.max(Date.now() + 1000, state.restEndTime + deltaSec * 1000);
  }

  function stopRestTimer() {
    clearInterval(state.restTimerId);
    state.restEndTime = 0;
    document.title = _BASE_TITLE;
    document.getElementById("restTimer").classList.add("hidden");
  }

  async function saveLiveWorkout() {
    const lw = state.liveWorkout;
    if (!lw) return;

    let doneCount = 0;
    let uncheckedEnteredCount = 0;
    let uncheckedTouchedCount = 0;
    lw.exercises.forEach((ex) => {
      ex.sets.forEach((s) => {
        const hasVal = Number(s.weight_kg || 0) > 0 || Number(s.reps || 0) > 0;
        if (s.done) doneCount++;
        else if (hasVal) {
          uncheckedEnteredCount++;
          if (s.touched) uncheckedTouchedCount++;
        }
      });
    });

    let includeUnchecked = false;
    if (doneCount === 0 && uncheckedEnteredCount > 0) {
      if (!confirm(`No sets are marked ✓ yet, but ${uncheckedEnteredCount} set(s) have values entered.\n\nClick OK to include all entered sets and save, or Cancel to keep editing.`)) {
        return;
      }
      includeUnchecked = true;
    } else if (doneCount > 0 && uncheckedTouchedCount > 0) {
      includeUnchecked = confirm(
        `You edited ${uncheckedTouchedCount} set(s) without tapping ✓.\n\nClick OK to include them too, or Cancel to save only the ${doneCount} checked ✓ set(s).`
      );
    } else if (doneCount === 0 && uncheckedEnteredCount === 0) {
      return toast("Log at least one set before saving");
    }

    const dur = Math.max(1, Math.round((Date.now() - lw.started_at) / 60000));
    const res = await api("/api/workouts/sessions", {
      method: "POST",
      body: JSON.stringify({
        template_id: lw.template_id,
        name: lw.name,
        duration_min: dur,
        notes: document.getElementById("lwNotes").value.trim(),
        exercises: lw.exercises.map((ex) => ({
          exercise_id: ex.exercise_id,
          sets: ex.sets
            .filter((s) => s.done || (includeUnchecked && (doneCount === 0 || s.touched) && (Number(s.weight_kg || 0) > 0 || Number(s.reps || 0) > 0)))
            .map((s) => ({ ...s, done: true })),
        })),
      }),
    });
    clearWorkoutDraft();
    document.getElementById("workoutModal").classList.add("hidden");
    restoreWorkoutFocus();
    toast(`Workout saved (${res.saved_sets} sets logged)`);
    await refreshCore();
    await switchView("progress");
  }

  /* ================= PROGRESS & EDITABLE SESSION HISTORY ================= */
  function computePersonalRecords(sessions) {
    // Walk chronologically (oldest -> newest) to detect record-setting working sets per exercise
    const ordered = [...(sessions || [])].sort(
      (a, b) => a.session_date.localeCompare(b.session_date) || a.id - b.id
    );
    const bestByEx = new Map();
    const prSetIds = new Set();
    const prExercisesBySession = new Map();
    const bestMetricByEx = new Map();

    for (const s of ordered) {
      for (const ex of s.exercises || []) {
        const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
        let topScoreWeighted = 0;
        let topSetWeighted = null;
        let topScoreRep = 0;
        let topSetRep = null;
        for (const st of ex.sets || []) {
          if (st.set_type !== "working" || !st.done) continue;
          const w = Number(st.weight_kg || 0);
          const r = Number(st.reps || 0);
          if (isTimed || (ex.is_bodyweight && w <= 0)) {
            if (r > topScoreRep) {
              topScoreRep = r;
              topSetRep = st;
            }
          } else {
            const score = estimateE1RMClient(w, r);
            if (score > topScoreWeighted) {
              topScoreWeighted = score;
              topSetWeighted = st;
            }
          }
        }
        const candidates = [];
        if (topSetWeighted && topScoreWeighted > 0) {
          candidates.push({ mode: "e1rm", isTimed: false, score: topScoreWeighted, setObj: topSetWeighted });
        }
        if (topSetRep && topScoreRep > 0) {
          candidates.push({ mode: "reps", isTimed: true, score: topScoreRep, setObj: topSetRep });
        }
        for (const c of candidates) {
          const key = `${ex.exercise_id}:${c.mode}`;
          const prev = bestByEx.get(key);
          if (prev === undefined) {
            bestByEx.set(key, c.score);
            bestMetricByEx.set(key, { score: c.score, isTimed: c.isTimed });
          } else if (c.score > prev + 0.01) {
            bestByEx.set(key, c.score);
            bestMetricByEx.set(key, { score: c.score, isTimed: c.isTimed });
            prSetIds.add(c.setObj.id);
            if (!prExercisesBySession.has(s.id)) prExercisesBySession.set(s.id, new Set());
            prExercisesBySession.get(s.id).add(ex.exercise_id);
          }
        }
      }
    }
    return { prSetIds, prExercisesBySession, bestMetricByEx };
  }

  async function renderProgress() {
    const container = document.getElementById("view-progress");
    const hasProgress = state.progressList.length > 0;
    const hasSessions = state.sessions.length > 0;
    const prData = computePersonalRecords(state.sessions);

    if (!hasSessions && !hasProgress) {
      container.innerHTML = `
        <div class="card empty-state" style="padding:36px 24px;">
          <h3 style="margin:0 0 8px;">No workouts logged yet</h3>
          <p class="subtitle" style="margin:0 0 16px;">Log your first session to unlock strength trend charts, automatic PR badges, and recovery checks.</p>
          <button type="button" class="primary-btn iron" id="progStartFirstBtn">Start First Workout</button>
        </div>
      `;
      document.getElementById("progStartFirstBtn").onclick = runSafe(async () => {
        if (state.liveWorkout) resumeLiveWorkout();
        else if (state.dashboard?.next_template) await startLiveWorkout(state.dashboard.next_template.id);
        else await switchView("gym");
      });
      return;
    }

    if (hasProgress && !state.progressList.some((e) => e.id === state.selectedExerciseId)) {
      state.selectedExerciseId = state.progressList[0].id;
    }
    let chartData = null;
    if (hasProgress && state.selectedExerciseId) {
      chartData = await api(`/api/workouts/progress?exercise_id=${state.selectedExerciseId}`);
    }

    const signals = state.deloadSignals || [];
    const deloadHtml = signals.length
      ? `
        <div class="callout-box warn mb-16">
          <h4>Deload &amp; Recovery Check (${signals.length} stalled lift${signals.length === 1 ? "" : "s"})</h4>
          <ul>
            ${signals.map((sig) => `<li><strong>${esc(sig.exercise_name)}:</strong> ${esc(sig.advice)}</li>`).join("")}
          </ul>
        </div>
      `
      : `
        <div class="card mb-16" style="padding:11px 16px;background:var(--food-soft);border-color:transparent;">
          <span style="font-size:13px;"><strong>Recovery Check:</strong> No deload signals detected — progression trend looks healthy.</span>
        </div>
      `;

    container.innerHTML = `
      ${deloadHtml}
      <div class="card mb-16">
        <div class="row-between mb-12">
          <div>
            <h3 style="margin:0;font-size:16px;">Strength Trend (Estimated 1RM / Top Set)</h3>
            <p class="subtitle">Estimated 1-rep max in kg (Epley formula), or reps/sec for bodyweight &amp; timed holds.</p>
          </div>
          ${hasProgress ? `
            <select class="select" id="progExSelect" style="max-width:260px;">
              ${state.progressList.map((e) => `<option value="${e.id}" ${e.id === state.selectedExerciseId ? "selected" : ""}>${esc(e.name)} (${e.sessions_count})</option>`).join("")}
            </select>
          ` : ""}
        </div>
        <div class="chart-wrap">${renderLineChart(chartData)}</div>
      </div>

      <h3 style="margin:0 0 10px;font-size:15px;">Recent Sessions (click any session to expand or edit)</h3>
      <div class="stack">
        ${state.sessions.length ? state.sessions.map((s) => renderSessionCard(s, prData)).join("") : `<div class="card empty-state">No workouts logged yet.</div>`}
      </div>
    `;

    const sel = document.getElementById("progExSelect");
    if (sel) sel.onchange = runSafe(async () => { state.selectedExerciseId = Number(sel.value); await renderProgress(); });

    container.querySelectorAll("[data-toggle-sess]").forEach((el) => {
      const toggle = () => {
        const sid = Number(el.dataset.toggleSess);
        if (state.expandedSessions.has(sid)) {
          state.expandedSessions.delete(sid);
          if (state.editingSessionId === sid) state.editingSessionId = null;
        } else {
          state.expandedSessions.add(sid);
        }
        renderProgress();
      };
      el.onclick = toggle;
      bindActivateKey(el, toggle);
    });

    container.querySelectorAll("[data-edit-sess]").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const sid = Number(btn.dataset.editSess);
        state.expandedSessions.add(sid);
        state.editingSessionId = state.editingSessionId === sid ? null : sid;
        renderProgress();
      };
    });

    container.querySelectorAll("[data-save-sess]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        const sid = Number(btn.dataset.saveSess);
        const sess = state.sessions.find((x) => x.id === sid);
        if (!sess) return;
        const card = container.querySelector(`[data-sess-card="${sid}"]`);
        const notes = card.querySelector(".se-notes")?.value.trim() || "";
        const exercisesPayload = sess.exercises.map((ex, ei) => {
          const rows = Array.from(card.querySelectorAll(`[data-se-row="${ei}"]`));
          return {
            exercise_id: ex.exercise_id,
            sets: rows.map((tr) => ({
              set_type: tr.querySelector(".se-type")?.value || "working",
              weight_kg: Number(tr.querySelector(".se-w")?.value || 0),
              reps: Number(tr.querySelector(".se-r")?.value || 0),
              rpe: tr.querySelector(".se-rpe")?.value || null,
              done: true,
            })).filter((st) => st.reps > 0 || st.weight_kg > 0),
          };
        });
        await api(`/api/workouts/sessions/${sid}`, {
          method: "PUT",
          body: JSON.stringify({ notes, exercises: exercisesPayload }),
        });
        state.editingSessionId = null;
        toast("Session updated");
        await renderActiveView();
      });
    });

    container.querySelectorAll("[data-del-sess]").forEach((btn) => {
      btn.onclick = runSafe(async (e) => {
        e.stopPropagation();
        if (!confirm("Delete this workout session?")) return;
        await api(`/api/workouts/sessions/${btn.dataset.delSess}`, { method: "DELETE" });
        toast("Session deleted");
        await renderActiveView();
      });
    });
  }

  function renderSessionCard(s, prData = null) {
    const isExpanded = state.expandedSessions.has(s.id);
    const isEditing = state.editingSessionId === s.id;
    const sessPrEx = prData?.prExercisesBySession?.get(s.id);
    const prSetIds = prData?.prSetIds || new Set();
    return `
      <div class="card" data-sess-card="${s.id}">
        <div class="row-between session-card-head" role="button" tabindex="0" aria-expanded="${isExpanded ? "true" : "false"}" data-toggle-sess="${s.id}">
          <div>
            <strong>${esc(s.name)}</strong>
            ${s.is_demo ? `<span class="badge amber">Demo</span>` : ""}
            ${sessPrEx?.size ? `<span class="badge pr" title="${sessPrEx.size} personal record${sessPrEx.size === 1 ? "" : "s"}">PR${sessPrEx.size > 1 ? ` ×${sessPrEx.size}` : ""}</span>` : ""}
            <div class="subtitle">${esc(s.session_date)} · ${s.duration_min}m · ${s.working_sets_count} working sets · ${Math.round(s.total_volume_kg)} kg volume</div>
          </div>
          <div class="btn-row">
            <button type="button" class="chip-btn" data-edit-sess="${s.id}">${isEditing ? "Cancel Edit" : "Edit Sets"}</button>
            <button type="button" class="chip-btn">${isExpanded ? "Collapse ▲" : "Details ▼"}</button>
            <button type="button" class="icon-btn sm" data-del-sess="${s.id}" title="Delete session" aria-label="Delete ${esc(s.name)}">✕</button>
          </div>
        </div>
        ${!isExpanded && s.notes ? `<p class="subtitle" style="margin-top:8px;">“${esc(s.notes)}”</p>` : ""}
        ${!isExpanded ? `
          <div class="tag-cloud mt-12">
            ${s.exercises.filter((ex) => Array.isArray(ex.sets) && ex.sets.length > 0).map((ex) => {
              const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
              const top = ex.sets.reduce((best, cur) => (cur.weight_kg > best.weight_kg || (cur.weight_kg === best.weight_kg && cur.reps > best.reps) ? cur : best), ex.sets[0]);
              const isPr = sessPrEx?.has(ex.exercise_id);
              return `<span class="badge ${isPr ? "iron" : ""}">${esc(ex.exercise_name)}: ${isTimed ? `${top.reps}s` : `${formatWeight(top.weight_kg)} × ${top.reps}`}${isPr ? ` <span class="badge pr">PR</span>` : ""}</span>`;
            }).join("")}
          </div>
        ` : `
          <div class="session-detail">
            ${isEditing ? `
              <div class="mb-12">
                <label class="field-label">Session Notes</label>
                <input class="input se-notes" value="${esc(s.notes || "")}" />
              </div>
            ` : (s.notes ? `<p class="subtitle" style="margin:0 0 10px;">“${esc(s.notes)}”</p>` : "")}

            ${s.exercises.map((ex, ei) => {
              const isTimed = ex.metric_type === "timed_sec" || ex.metric_type === "per_side_sec";
              const isPrEx = sessPrEx?.has(ex.exercise_id);
              return `
                <div style="margin-bottom:10px;">
                  <strong>${esc(ex.exercise_name)}</strong>
                  ${isPrEx ? `<span class="badge pr">PR</span>` : ""}
                  ${ex.load_mode === "per_dumbbell" ? `<span class="badge">each DB</span>` : ""}
                  ${ex.is_unilateral ? `<span class="badge">per side</span>` : ""}
                  <table class="session-table">
                    <thead>
                      <tr><th>#</th><th>Type</th><th>Weight (kg)</th><th>${isTimed ? "Seconds" : "Reps"}</th><th>RPE</th></tr>
                    </thead>
                    <tbody>
                      ${ex.sets.map((st, si) => isEditing ? `
                        <tr data-se-row="${ei}">
                          <td>${si + 1}</td>
                          <td>
                            <select class="select se-type" style="padding:4px 6px;font-size:12px;">
                              <option value="working" ${st.set_type === "working" ? "selected" : ""}>Work</option>
                              <option value="warmup" ${st.set_type === "warmup" ? "selected" : ""}>Warm</option>
                              <option value="amrap" ${st.set_type === "amrap" ? "selected" : ""}>AMRAP</option>
                            </select>
                          </td>
                          <td><input class="input se-w" type="number" step="0.5" min="0" value="${st.weight_kg}" style="padding:4px 7px;" /></td>
                          <td><input class="input se-r" type="number" min="0" value="${st.reps}" style="padding:4px 7px;" /></td>
                          <td><input class="input se-rpe" type="number" step="0.5" min="5" max="10" value="${st.rpe ?? ""}" placeholder="—" style="padding:4px 6px;" /></td>
                        </tr>
                      ` : `
                        <tr>
                          <td>${si + 1}${prSetIds.has(st.id) ? ` <span class="badge pr">PR</span>` : ""}</td>
                          <td>${esc(st.set_type)}</td>
                          <td>${isTimed && st.weight_kg === 0 ? "BW" : formatWeight(st.weight_kg)}</td>
                          <td>${st.reps}${isTimed ? "s" : ""}</td>
                          <td>${st.rpe ?? "—"}</td>
                        </tr>
                      `).join("")}
                    </tbody>
                  </table>
                </div>
              `;
            }).join("")}

            ${isEditing ? `
              <div class="btn-row">
                <button type="button" class="primary-btn iron" data-save-sess="${s.id}">Save Session Changes</button>
              </div>
            ` : ""}
          </div>
        `}
      </div>
    `;
  }

  function renderLineChart(data) {
    if (!data || !data.points || !data.points.length) {
      return `<div class="empty-state">Log a session for this exercise to see your curve.</div>`;
    }
    const pts = data.points;
    const isTimed = data.exercise.metric_type === "timed_sec" || data.exercise.metric_type === "per_side_sec";
    const isBw = !!data.exercise.is_bodyweight && pts.every((p) => p.top_weight === 0);
    const values = pts.map((p) => (isTimed || isBw ? p.top_reps : (p.best_e1rm || p.top_weight)));
    const minV = Math.min(...values);
    const maxV = Math.max(...values);
    const pad = Math.max(2, (maxV - minV) * 0.25);
    const lo = Math.max(0, minV - pad);
    const hi = maxV + pad;
    const W = 720, H = 200, L = 58, R = 24, T = 22, B = 32;
    const xOf = (i) => (pts.length === 1 ? (W + L - R) / 2 : L + (i / (pts.length - 1)) * (W - L - R));
    const yOf = (v) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
    const poly = pts.map((p, i) => `${xOf(i).toFixed(1)},${yOf(values[i]).toFixed(1)}`).join(" ");
    const unitLabel = isTimed ? "sec" : (isBw ? "reps" : "kg e1RM");

    return `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Strength progression chart">
        <line x1="${L}" y1="${H - B}" x2="${W - R}" y2="${H - B}" stroke="var(--border)" />
        <line x1="${L}" y1="${T}" x2="${W - R}" y2="${T}" stroke="var(--border)" stroke-dasharray="4 4" />
        <text x="6" y="${T + 5}" fill="var(--muted)" font-size="11">${hi.toFixed(0)} ${unitLabel}</text>
        <text x="6" y="${H - B}" fill="var(--muted)" font-size="11">${lo.toFixed(0)}</text>
        ${pts.length > 1 ? `<polyline fill="none" stroke="var(--iron)" stroke-width="3" stroke-linejoin="round" stroke-linecap="round" points="${poly}" />` : ""}
        ${pts.map((p, i) => `
          <circle cx="${xOf(i)}" cy="${yOf(values[i])}" r="5" fill="var(--iron)" />
          <text x="${xOf(i)}" y="${yOf(values[i]) - 10}" text-anchor="middle" fill="var(--text)" font-size="11" font-weight="600">${values[i]}</text>
          <text x="${xOf(i)}" y="${H - 10}" text-anchor="middle" fill="var(--muted)" font-size="11">${p.date.slice(5)}</text>
        `).join("")}
      </svg>
    `;
  }

  /* ================= PANTRY & SETTINGS ================= */
  function renderSettings() {
    const container = document.getElementById("view-settings");
    const training = new Set(state.settings.training_days || [0, 1, 3, 4]);
    container.innerHTML = `
      <div class="grid-2">
        <div class="card stack">
          <h3 style="margin:0;">Training Schedule</h3>
          <p class="subtitle" style="margin:0;">Used to suggest easy, high-protein dinners on lift days.</p>
          <div class="btn-row">
            ${DAY_NAMES.map((name, idx) => `<button class="chip-btn iron ${training.has(idx) ? "active" : ""}" data-tday="${idx}">${name}</button>`).join("")}
          </div>
          <div class="row mt-8">
            <label class="field-label" style="margin:0;white-space:nowrap;">Default meal servings:</label>
            <input class="input" type="number" min="1" max="12" id="defServingsInp" value="${state.settings.default_servings || 2}" style="max-width:86px;" />
          </div>
          <label class="row" style="margin-top:4px;cursor:pointer;">
            <input type="checkbox" id="hidePantryToggle" ${state.settings.hide_pantry_in_grocery ? "checked" : ""} />
            <span>Auto-hide stocked pantry staples from Grocery List</span>
          </label>
          <label class="row" style="margin-top:4px;cursor:pointer;">
            <input type="checkbox" id="showMacrosToggle" ${state.settings.show_macros ? "checked" : ""} />
            <span>Show optional macro estimates (kcal / P / C / F)</span>
          </label>
          <div class="stack mt-12" style="border-top:1px solid var(--border);padding-top:14px;gap:10px;">
            <div class="settings-action-row">
              <span class="settings-action-label">Export</span>
              <div class="btn-row">
                <a class="ghost-btn" href="/api/export" download="daily-fuel-backup.json">Export JSON</a>
                <a class="ghost-btn" href="/api/export/workouts.csv" download="daily-fuel-workouts.csv">Workouts CSV</a>
              </div>
            </div>
            <div class="settings-action-row">
              <span class="settings-action-label">Import</span>
              <div class="import-controls">
                <select class="select import-mode-select" id="importModeSelect" aria-label="Import mode">
                  <option value="merge">Merge (safe)</option>
                  <option value="replace">Replace all</option>
                </select>
                <input type="file" id="importJsonInput" accept=".json,application/json" class="hidden" />
                <button class="ghost-btn" id="importJsonBtn" type="button">Import JSON</button>
              </div>
            </div>
            <div class="settings-action-row">
              <span class="settings-action-label">Maintenance</span>
              <div class="btn-row">
                <button class="ghost-btn" id="createDbSnapshotBtn" type="button">Save SQLite Snapshot</button>
                <button class="danger-btn" id="clearDemoBtn" type="button">Clear Demo Sessions</button>
              </div>
            </div>
            <div class="subtitle" id="importStatusInfo" style="margin:0;"></div>
            <div class="subtitle" id="dbBackupsInfo" style="margin:0;">Checking local snapshots…</div>
          </div>
        </div>

        <div class="card stack">
          <h3 style="margin:0;">Pantry Staples</h3>
          <form id="addPantryForm" class="row">
            <input class="input" id="pName" placeholder="Add staple (e.g. cumin, pasta, rice)" />
            <button class="primary-btn" type="submit">Add</button>
          </form>
          <div class="tag-cloud" style="max-height:260px;overflow:auto;">
            ${state.pantry.map((p) => `
              <button class="chip-btn food ${p.in_stock ? "active" : ""}" data-pid="${p.id}" data-stock="${p.in_stock ? 0 : 1}" title="Toggle in stock">
                ${p.in_stock ? "✓" : "○"} ${esc(p.name)}
              </button>
            `).join("")}
          </div>
          <p class="subtitle" style="margin:0;">Green = in stock (won't clutter your shopping list).</p>
        </div>
      </div>
    `;

    container.querySelectorAll("[data-tday]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        const idx = Number(btn.dataset.tday);
        if (training.has(idx)) training.delete(idx); else training.add(idx);
        await api("/api/settings", { method: "PUT", body: JSON.stringify({ training_days: Array.from(training).sort() }) });
        toast("Training days saved");
        await renderActiveView();
      });
    });
    document.getElementById("defServingsInp").onchange = runSafe(async (e) => {
      const val = Math.max(1, Math.min(12, Number(e.target.value || 2)));
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ default_servings: val }) });
      state.settings.default_servings = val;
      toast("Default servings updated");
    });
    document.getElementById("hidePantryToggle").onchange = runSafe(async (e) => {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ hide_pantry_in_grocery: e.target.checked }) });
      state.settings.hide_pantry_in_grocery = e.target.checked;
      toast("Preference saved");
    });
    document.getElementById("showMacrosToggle").onchange = runSafe(async (e) => {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ show_macros: e.target.checked }) });
      state.settings.show_macros = e.target.checked;
      toast(e.target.checked ? "Optional macro estimates enabled" : "Macro estimates hidden");
    });
    document.getElementById("clearDemoBtn").onclick = runSafe(async () => {
      if (!confirm("Remove the pre-seeded demo workout sessions?")) return;
      await api("/api/demo/clear", { method: "POST" });
      toast("Demo sessions removed");
      await renderActiveView();
    });

    const snapInfoEl = document.getElementById("dbBackupsInfo");
    const refreshSnaps = async () => {
      try {
        const res = await api("/api/backups");
        const list = res.backups || [];
        if (snapInfoEl) {
          snapInfoEl.textContent = list.length
            ? `${list.length} local snapshot(s) in data/backups/ · Latest: ${list[0].filename} (${list[0].size_kb} KB)`
            : "No local SQLite snapshots yet — click Save SQLite Snapshot anytime.";
        }
      } catch {
        if (snapInfoEl) snapInfoEl.textContent = "";
      }
    };
    refreshSnaps();
    const snapBtn = document.getElementById("createDbSnapshotBtn");
    if (snapBtn) {
      snapBtn.onclick = runSafe((e) =>
        withButtonLock(e.currentTarget, async () => {
          const res = await api("/api/backup", { method: "POST", body: "{}" });
          toast(`Snapshot saved: ${res.backup.filename} (${res.backup.size_kb} KB)`);
          await refreshSnaps();
        })
      );
    }
    const importBtn = document.getElementById("importJsonBtn");
    const importInput = document.getElementById("importJsonInput");
    const importModeSel = document.getElementById("importModeSelect");
    const importStatusEl = document.getElementById("importStatusInfo");
    if (importBtn && importInput) {
      importBtn.onclick = () => importInput.click();
      importInput.onchange = runSafe(async () => {
        const file = importInput.files?.[0];
        if (!file) return;
        const mode = importModeSel?.value === "replace" ? "replace" : "merge";
        if (mode === "replace") {
          if (!confirm("Replace ALL existing recipes, pantry items, meal plans, exercises, and workouts with this backup file? This cannot be undone.")) {
            importInput.value = "";
            return;
          }
        }
        try {
          await withButtonLock(importBtn, async () => {
            const rawText = await file.text();
            let parsed;
            try {
              parsed = JSON.parse(rawText);
            } catch {
              throw new Error("Selected file is not valid JSON");
            }
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
              throw new Error("Backup JSON must be an object");
            }
            const res = await api("/api/import", {
              method: "POST",
              body: JSON.stringify({ ...parsed, mode }),
            });
            const imp = res.imported || {};
            const sk = res.skipped || {};
            const parts = [
              `${imp.recipes || 0} recipes`,
              `${imp.pantry_items || 0} pantry`,
              `${imp.exercises || 0} exercises`,
              `${imp.workout_sessions || 0} workouts`,
              `${imp.workout_sets || 0} sets`,
            ];
            const skipTotal = Object.values(sk).reduce((a, b) => a + Number(b || 0), 0);
            const summary = `Imported ${parts.join(", ")} (${mode} mode${skipTotal > 0 ? ` · ${skipTotal} duplicate(s) skipped` : ""}).`;
            if (importStatusEl) importStatusEl.textContent = summary;
            toast(summary);
            if (mode === "replace") state.matches = null;
            await refreshCore();
            await ensureExercisesLoaded(true);
            state.selectedExerciseId = null;
            const prevStatus = summary;
            await renderActiveView();
            const newStatusEl = document.getElementById("importStatusInfo");
            if (newStatusEl) newStatusEl.textContent = prevStatus;
          });
        } finally {
          importInput.value = "";
        }
      });
    }
    document.getElementById("addPantryForm").onsubmit = runSafe(async (e) => {
      e.preventDefault();
      const name = document.getElementById("pName").value.trim();
      if (!name) return;
      await api("/api/pantry", { method: "POST", body: JSON.stringify({ name, in_stock: true }) });
      await renderActiveView();
    });
    container.querySelectorAll("[data-pid]").forEach((btn) => {
      btn.onclick = runSafe(async () => {
        await api(`/api/pantry/${btn.dataset.pid}`, { method: "PUT", body: JSON.stringify({ in_stock: btn.dataset.stock === "1" }) });
        await renderActiveView();
      });
    });
  }

  /* ================= BOOT ================= */
  function wireGlobal() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.onclick = () => switchView(btn.dataset.view);
    });
    const mobBtn = document.getElementById("mobileNavBtn");
    const scrim = document.getElementById("sidebarScrim");
    const sb = document.getElementById("sidebar");
    if (mobBtn && sb && scrim) {
      mobBtn.onclick = () => {
        const opening = !sb.classList.contains("open");
        sb.classList.toggle("open", opening);
        scrim.classList.toggle("hidden", !opening);
        mobBtn.setAttribute("aria-expanded", String(opening));
      };
      scrim.onclick = closeMobileSidebar;
    }
    document.getElementById("howToBtn").onclick = () => {
      localStorage.removeItem("dfi_hide_onboarding");
      switchView("today");
    };
    document.getElementById("themeToggle").onclick = runSafe(async () => {
      const next = state.settings.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ theme: next }) });
    });
    document.getElementById("appModalClose").onclick = closeModal;
    document.getElementById("appModal").onclick = (e) => { if (e.target.id === "appModal") closeModal(); };
    document.getElementById("lwNotes").oninput = () => saveWorkoutDraft();
    document.getElementById("lwClose").onclick = () => {
      saveWorkoutDraft();
      stopElapsedClock();
      document.getElementById("workoutModal").classList.add("hidden");
      restoreWorkoutFocus();
      toast("Workout draft kept — tap Resume anytime");
      if (state.view === "today") renderToday();
      else if (state.view === "gym") renderGym();
    };
    document.getElementById("lwCancel").onclick = () => {
      if (!confirm("Discard this workout session?")) return;
      clearWorkoutDraft();
      document.getElementById("workoutModal").classList.add("hidden");
      restoreWorkoutFocus();
      toast("Workout discarded");
      if (state.view === "today") renderToday();
      else if (state.view === "gym") renderGym();
    };
    document.getElementById("lwSave").onclick = runSafe((e) =>
      withButtonLock(e.currentTarget, saveLiveWorkout)
    );
    document.getElementById("restMinus15").onclick = () => adjustRestTimer(-15);
    document.getElementById("restPlus30").onclick = () => adjustRestTimer(30);
    document.getElementById("restSkip").onclick = stopRestTimer;

    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      const sbEl = document.getElementById("sidebar");
      const appM = document.getElementById("appModal");
      const lwM = document.getElementById("workoutModal");
      if (sbEl && sbEl.classList.contains("open")) {
        closeMobileSidebar();
      } else if (appM && !appM.classList.contains("hidden")) {
        closeModal();
      } else if (lwM && !lwM.classList.contains("hidden")) {
        saveWorkoutDraft();
        stopElapsedClock();
        lwM.classList.add("hidden");
        restoreWorkoutFocus();
        if (state.view === "today") renderToday();
        else if (state.view === "gym") renderGym();
      }
    });
  }

  async function init() {
    state.liveWorkout = loadWorkoutDraft();
    wireGlobal();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("sw.js").catch(() => {});
    }
    await renderActiveView();
  }

  init().catch((err) => {
    console.error(err);
    toast("Failed to connect to local server");
  });
})();
