/* ==========================================================================
   Bandori Chess Arena — Interactive Frontend
   - Pieces live in their own layer and travel between squares (animated)
   - Pointer-based click + drag input with real hover / selection feedback
   - Toasts, confirm dialog and button busy states instead of alert()
   ========================================================================== */
(() => {
  "use strict";

  const FILES = ["a", "b", "c", "d", "e", "f", "g", "h"];
  const CLASS_ORDER = [
    "brilliant",
    "great",
    "best",
    "excellent",
    "good",
    "book",
    "inaccuracy",
    "mistake",
    "miss",
    "blunder",
  ];

  const $ = (id) => document.getElementById(id);
  const SVGS = window.CHESS_PIECE_SVGS || {};

  const MOVE_MS = 230;
  const AI_THINK_MS = 560;
  const reducedMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  if (reducedMotion) document.documentElement.style.setProperty("--move-ms", "0ms");
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, reducedMotion ? Math.min(ms, 40) : ms));

  // ── WebAudio Synthesizer (no external audio files) ─────────────────────
  const SoundFX = {
    enabled: true,
    volume: 0.8,
    ctx: null,
    master: null,
    _ensure() {
      if (!this.ctx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (AudioCtx) {
          this.ctx = new AudioCtx();
          this.master = this.ctx.createGain();
          this.master.connect(this.ctx.destination);
        }
      }
      if (this.ctx && this.ctx.state === "suspended") this.ctx.resume();
      if (this.master) this.master.gain.value = this.enabled ? this.volume : 0;
    },
    play(kind) {
      if (!this.enabled || this.volume <= 0) return;
      try {
        this._ensure();
        if (!this.ctx) return;
        const now = this.ctx.currentTime;
        const osc = this.ctx.createOscillator();
        const gain = this.ctx.createGain();
        osc.connect(gain);
        gain.connect(this.master || this.ctx.destination);

        if (kind === "capture") {
          osc.type = "triangle";
          osc.frequency.setValueAtTime(210, now);
          osc.frequency.exponentialRampToValueAtTime(75, now + 0.09);
          gain.gain.setValueAtTime(0.26, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.095);
          osc.start(now);
          osc.stop(now + 0.1);
        } else if (kind === "check") {
          osc.type = "sine";
          osc.frequency.setValueAtTime(580, now);
          osc.frequency.exponentialRampToValueAtTime(880, now + 0.14);
          gain.gain.setValueAtTime(0.2, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.16);
          osc.start(now);
          osc.stop(now + 0.17);
        } else if (kind === "end") {
          osc.type = "triangle";
          osc.frequency.setValueAtTime(440, now);
          osc.frequency.setValueAtTime(554, now + 0.11);
          osc.frequency.setValueAtTime(659, now + 0.22);
          gain.gain.setValueAtTime(0.2, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.42);
          osc.start(now);
          osc.stop(now + 0.44);
        } else if (kind === "select") {
          osc.type = "sine";
          osc.frequency.setValueAtTime(520, now);
          osc.frequency.exponentialRampToValueAtTime(700, now + 0.035);
          gain.gain.setValueAtTime(0.06, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.045);
          osc.start(now);
          osc.stop(now + 0.05);
        } else {
          // Crisp wooden move knock
          osc.type = "sine";
          osc.frequency.setValueAtTime(165, now);
          osc.frequency.exponentialRampToValueAtTime(68, now + 0.065);
          gain.gain.setValueAtTime(0.24, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
          osc.start(now);
          osc.stop(now + 0.075);
        }
      } catch (_) {
        /* audio is best-effort */
      }
    },
  };

  // ── Application State ──────────────────────────────────────────────────
  const App = {
    state: null,
    catalogBands: [],
    catalogChars: [],
    selectedBandFilter: "all",
    pickerChar: "",
    flipped: false,
    viewPly: 0, // 0..moves.length
    selectedSq: null,
    pendingPromo: null,
    hintArrow: null, // {from, to}
    userArrows: [], // [{from, to}]
    markedSquares: new Set(),
    hl: null, // {from, to} last-move highlight currently shown
    showEvalBar: true,
    voice: {
      enabled: true,
      volume: 0.9,
      speed: 1.0,
      language: "Japanese",
      sfx_volume: 0.8,
      available: false,
      llm_disable_thinking: true,
    },
    lastSfxVolume: 0.8,
    currentAudio: null,
    busy: false, // locks board input while a move / animation chain runs
    gameSeq: 0, // bumped on every new game so stale async chains can bail out
    clocks: { white: 600, black: 600, inc: 0, unlimited: false },
    clockTimer: null,
    timeoutInFlight: false,
    lowTimeWarned: false,
    idleThinkSec: 0,
    // board DOM caches
    squares: new Map(), // view index (row * 8 + col) -> element
    pieceEls: new Map(), // square -> piece element
    pieceMap: {}, // square -> piece code currently displayed
    pointer: null, // active left-button pointer interaction
    rightDrag: null, // {sq}
    rightPreview: null, // {from, to}
    hoverSq: null,
    badgeKey: "",
    activeTab: "play",
    archiveOnlyUnsolved: false,
    sidebarCollapsed: false,
    subtitleKey: "",
    subtitleExpanded: false,
    renderedSubtitleKey: "",
    subtitlePointer: null,
    // Key of the assistant line currently being presented in galgame style, so a
    // re-render never restarts the typewriter on the same message.
    lastPresentedKey: "",
    webActor: null,
    voiceSeq: 0,
    voiceRequest: null,
    commentarySeq: 0,
    lastActorTapAt: 0,
    actorTapStep: 0,
  };

  // ── Small helpers ──────────────────────────────────────────────────────
  async function apiGet(url) {
    const r = await fetch(url);
    const data = await r.json();
    if (!data.ok) throw new Error(data.error || "请求失败");
    return data;
  }

  async function apiPost(url, body = {}) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    if (!data.ok) throw new Error(data.error || "请求失败");
    return data;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[c]));
  }

  function toast(message, kind = "info", ms = 3400) {
    const stack = $("toastStack");
    if (!stack) return;
    while (stack.children.length >= 4) stack.firstElementChild.remove();
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    stack.appendChild(el);
    requestAnimationFrame(() => el.classList.add("show"));
    setTimeout(() => {
      el.classList.remove("show");
      setTimeout(() => el.remove(), 280);
    }, ms);
  }

  function confirmDialog(title, text, okLabel = "确定") {
    return new Promise((resolve) => {
      const modal = $("confirmModal");
      const ok = $("btnConfirmOk");
      const cancel = $("btnConfirmCancel");
      $("confirmTitle").textContent = title;
      $("confirmText").textContent = text;
      ok.textContent = okLabel;
      modal.classList.remove("hidden");
      ok.focus();
      const finish = (value) => {
        modal.classList.add("hidden");
        ok.onclick = null;
        cancel.onclick = null;
        modal.onclick = null;
        resolve(value);
      };
      ok.onclick = () => finish(true);
      cancel.onclick = () => finish(false);
      modal.onclick = (ev) => {
        if (ev.target === modal) finish(false);
      };
      App.confirmCancel = () => finish(false);
    });
  }

  /** True while the active board holds an unfinished, normal game. */
  function hasUnfinishedGame() {
    const s = App.state;
    return !!(s && (s.moves || []).length > 0 && !s.outcome?.over && !s.drill && !s.archive_view);
  }

  /**
   * Ask before replacing the active session. Returns null when the user
   * cancels; otherwise `{ saveCurrent }` tells the request whether to keep
   * the unfinished game as an interrupted record.
   */
  async function confirmUnfinishedSwitch() {
    if (!hasUnfinishedGame()) return { saveCurrent: false };
    const save = await confirmDialog(
      "当前对局尚未完成",
      "是否将当前对局保存为『中途对局』后再继续？保存后可在『棋局记录』里找到它，并可从任意一手重新开始。",
      "保存并继续",
    );
    if (save) return { saveCurrent: true };
    const discard = await confirmDialog(
      "不保存当前对局？",
      "当前对局不会进入历史记录，确定要继续吗？",
      "不保存并继续",
    );
    return discard ? { saveCurrent: false } : null;
  }

  /** Runs `fn` with a button locked + optional busy label. */
  async function withButton(btn, busyLabel, fn) {
    if (!btn) return fn();
    if (btn.disabled) return undefined;
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("is-busy");
    if (busyLabel) btn.textContent = busyLabel;
    try {
      return await fn();
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-busy");
      if (busyLabel) btn.innerHTML = original;
    }
  }

  function parseFenPieces(fen) {
    const map = {};
    const placement = (fen || "").split(" ")[0];
    const rows = placement.split("/");
    for (let r = 0; r < rows.length; r++) {
      let fileIdx = 0;
      for (const ch of rows[r]) {
        if (ch >= "1" && ch <= "8") {
          fileIdx += parseInt(ch, 10);
        } else {
          const sq = FILES[fileIdx] + (8 - r);
          const color = ch === ch.toUpperCase() ? "w" : "b";
          map[sq] = color + ch.toUpperCase();
          fileIdx++;
        }
      }
    }
    return map;
  }

  function parseTimeControl(tc) {
    const table = {
      bullet_1_0: [60, 0, false],
      blitz_3_2: [180, 2, false],
      blitz_5_0: [300, 0, false],
      rapid_10_0: [600, 0, false],
      rapid_15_10: [900, 10, false],
      unlimited: [0, 0, true],
    };
    const [sec, inc, unlim] = table[tc] || [600, 0, false];
    App.clocks = { white: sec, black: sec, inc, unlimited: unlim };
  }

  function formatClock(seconds, unlimited) {
    if (unlimited) return "∞";
    const s = Math.max(0, Math.floor(seconds));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }

  function pieceTextIcons(list) {
    const glyphs = {
      q: "♛", r: "♜", b: "♝", n: "♞", p: "♟",
      Q: "♕", R: "♖", B: "♗", N: "♘", P: "♙",
    };
    return (list || []).map((c) => glyphs[c] || c).join("");
  }

  function moveSoundKind(move) {
    if (!move) return "move";
    if (move.gives_check) return "check";
    if (move.is_capture) return "capture";
    return "move";
  }

  function playMoveSoundSoon(move, delay = MOVE_MS * 0.78) {
    const kind = moveSoundKind(move);
    setTimeout(() => SoundFX.play(kind), reducedMotion ? 0 : delay);
  }

  // ── View helpers ───────────────────────────────────────────────────────
  function moves() {
    return App.state?.moves || [];
  }

  function fenAtPly(ply) {
    if (!App.state) return "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
    const list = moves();
    if (ply <= 0) return App.state.start_fen;
    if (ply >= list.length) return App.state.fen;
    return list[ply - 1].fen_after;
  }

  function currentViewedMove() {
    const list = moves();
    if (App.viewPly <= 0 || App.viewPly > list.length) return null;
    return list[App.viewPly - 1];
  }

  function isAtLatestPly() {
    return !App.state || App.viewPly === moves().length;
  }

  function myPrefix() {
    return App.state?.user_color === "black" ? "b" : "w";
  }

  function canAct() {
    const s = App.state;
    return !!s && !s.outcome?.over && s.turn === s.user_color;
  }

  function canMovePiece(sq) {
    if (!canAct() || App.busy || !isAtLatestPly()) return false;
    const code = App.pieceMap[sq];
    return !!code && code.startsWith(myPrefix());
  }

  function legalTargetsFrom(sq) {
    if (!isAtLatestPly() || !App.state?.legal_moves || !sq) return [];
    return App.state.legal_moves[sq] || [];
  }

  // ── Board geometry ─────────────────────────────────────────────────────
  function viewColRow(sq) {
    const f = FILES.indexOf(sq[0]);
    const r = parseInt(sq[1], 10);
    return App.flipped ? [7 - f, r - 1] : [f, 8 - r];
  }

  function sqAtView(col, row) {
    if (col < 0 || col > 7 || row < 0 || row > 7) return null;
    const f = App.flipped ? 7 - col : col;
    const r = App.flipped ? row + 1 : 8 - row;
    return FILES[f] + r;
  }

  function squareFromEvent(ev) {
    const rect = $("boardOuter").getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const col = Math.floor(((ev.clientX - rect.left) / rect.width) * 8);
    const row = Math.floor(((ev.clientY - rect.top) / rect.height) * 8);
    return sqAtView(col, row);
  }

  function buildBoardOnce() {
    const boardEl = $("chessboard");
    boardEl.innerHTML = "";
    App.squares.clear();
    for (let idx = 0; idx < 64; idx++) {
      const el = document.createElement("div");
      el.className = "sq";
      const hint = document.createElement("div");
      hint.className = "hint";
      el.appendChild(hint);
      boardEl.appendChild(el);
      App.squares.set(idx, el);
    }
    layoutSquares();
  }

  /**
   * Size the board to a square that fits the space the stage actually has.
   *
   * The board lives in a grid column, and `aspect-ratio` alone loses to the column's
   * width track: the frame stretched into a rectangle and the pieces rendered squashed.
   * Measuring here and writing an explicit --board-size keeps both axes equal.
   */
  function fitBoard() {
    const frame = document.querySelector(".board-column .board-frame");
    const stage = document.querySelector(".board-column .board-stage");
    if (!frame || !stage) return;
    // Width the frame may use: the stage minus the eval bar and the gap beside it.
    const evalBar = $("evalBar");
    const evalW = evalBar ? evalBar.getBoundingClientRect().width + 12 : 0;
    const availW = Math.max(200, stage.clientWidth - evalW);
    const availH = Math.max(200, stage.clientHeight);
    const size = Math.floor(Math.min(availW, availH));
    if (size > 0) frame.style.setProperty("--board-size", `${size}px`);
    // Anything that derives from the board geometry must follow the new size.
    layoutSquares();
    repositionAllPieces();
  }

  /** (Re)assign every square element to its square for the current orientation. */
  function layoutSquares() {
    App.squares.forEach((el, idx) => {
      const col = idx % 8;
      const row = Math.floor(idx / 8);
      const sq = sqAtView(col, row);
      const rank = parseInt(sq[1], 10);
      const isLight = (FILES.indexOf(sq[0]) + rank) % 2 === 1;
      el.dataset.sq = sq;
      el.classList.toggle("light", isLight);
      el.classList.toggle("dark", !isLight);
      el.querySelectorAll(".coord").forEach((n) => n.remove());
      if (col === 0) {
        const rk = document.createElement("span");
        rk.className = "coord coord-rank";
        rk.textContent = String(rank);
        el.appendChild(rk);
      }
      if (row === 7) {
        const fl = document.createElement("span");
        fl.className = "coord coord-file";
        fl.textContent = sq[0];
        el.appendChild(fl);
      }
    });
  }

  // ── Piece layer ────────────────────────────────────────────────────────
  function setPieceTransform(el, sq) {
    const [c, r] = viewColRow(sq);
    el.style.transform = `translate(${c * 100}%, ${r * 100}%)`;
  }

  function setPieceCode(el, code) {
    const img = el.firstElementChild;
    if (!img || img.dataset.code === code) return;
    img.dataset.code = code;
    img.src = SVGS[code] || "";
    img.alt = code;
  }

  function spawnPiece(sq, code, fresh) {
    const el = document.createElement("div");
    el.className = "piece";
    const img = document.createElement("img");
    img.draggable = false;
    img.dataset.code = code;
    img.src = SVGS[code] || "";
    img.alt = code;
    el.appendChild(img);
    setPieceTransform(el, sq);
    if (fresh) {
      el.classList.add("fresh");
      setTimeout(() => el.classList.remove("fresh"), 320);
    }
    $("pieceLayer").appendChild(el);
    App.pieceEls.set(sq, el);
    return el;
  }

  function fadeOutPiece(el) {
    el.style.setProperty("--pos", el.style.transform || "none");
    el.classList.add("captured");
    setTimeout(() => el.remove(), 240);
  }

  function movePieceEl(el, to, code) {
    setPieceCode(el, code);
    el.classList.add("moving");
    setPieceTransform(el, to);
    clearTimeout(el._moveTimer);
    el._moveTimer = setTimeout(() => {
      el.classList.remove("moving");
      el.classList.add("landed");
      setTimeout(() => el.classList.remove("landed"), 260);
    }, MOVE_MS + 20);
  }

  function repositionAllPieces() {
    App.pieceEls.forEach((el, sq) => setPieceTransform(el, sq));
  }

  /**
   * Make the piece layer match `fen`.
   * Pieces that can be matched to a source square slide there; pieces that
   * disappear fade out (captures); brand-new pieces fade in.
   */
  function renderPosition(fen, opts = {}) {
    const target = parseFenPieces(fen);
    const cur = App.pieceMap;
    const animate = opts.animate !== false && !reducedMotion;
    const hintFrom = opts.from || null;
    const hintTo = opts.to || null;

    const departures = [];
    const arrivals = [];
    new Set([...Object.keys(cur), ...Object.keys(target)]).forEach((sq) => {
      if (cur[sq] === target[sq]) return;
      if (cur[sq]) departures.push(sq);
      if (target[sq]) arrivals.push(sq);
    });

    const depEls = new Map(departures.map((sq) => [sq, App.pieceEls.get(sq) || null]));
    const pairs = [];
    const usedDep = new Set();
    const usedArr = new Set();
    const link = (from, to) => {
      pairs.push([from, to]);
      usedDep.add(from);
      usedArr.add(to);
    };

    if (hintFrom && hintTo && hintFrom !== hintTo && departures.includes(hintFrom) && arrivals.includes(hintTo)) {
      link(hintFrom, hintTo);
    }

    const dist = (a, b) =>
      Math.max(
        Math.abs(FILES.indexOf(a[0]) - FILES.indexOf(b[0])),
        Math.abs(Number(a[1]) - Number(b[1]))
      );
    for (const to of arrivals) {
      if (usedArr.has(to)) continue;
      let best = null;
      let bestD = 99;
      for (const from of departures) {
        if (usedDep.has(from) || from === to) continue;
        if (cur[from] !== target[to]) continue;
        const d = dist(from, to);
        if (d < bestD) {
          bestD = d;
          best = from;
        }
      }
      if (best) link(best, to);
    }

    for (const [from, to] of pairs) {
      const el = depEls.get(from);
      App.pieceEls.delete(from);
      if (el) {
        App.pieceEls.set(to, el);
        if (animate) movePieceEl(el, to, target[to]);
        else {
          setPieceCode(el, target[to]);
          setPieceTransform(el, to);
        }
      } else {
        spawnPiece(to, target[to], animate);
      }
    }

    for (const from of departures) {
      if (usedDep.has(from)) continue;
      const el = depEls.get(from);
      if (!el) continue;
      if (arrivals.includes(from) && !usedArr.has(from)) {
        // Same square, different piece (promotion): swap the artwork in place.
        setPieceCode(el, target[from]);
        continue;
      }
      if (App.pieceEls.get(from) === el) App.pieceEls.delete(from);
      if (animate) fadeOutPiece(el);
      else el.remove();
    }

    for (const to of arrivals) {
      if (usedArr.has(to)) continue;
      spawnPiece(to, target[to], animate);
    }

    App.pieceMap = target;
  }

  /** Immediate slide used for the player's own move before the server answers. */
  function slidePiece(from, to) {
    const mover = App.pieceEls.get(from) || null;
    const victim = App.pieceEls.get(to) || null;
    if (victim && victim !== mover) {
      App.pieceEls.delete(to);
      fadeOutPiece(victim);
    }
    if (!mover) return;
    App.pieceEls.delete(from);
    App.pieceEls.set(to, mover);
    const next = { ...App.pieceMap, [to]: App.pieceMap[from] };
    delete next[from];
    App.pieceMap = next;
    movePieceEl(mover, to, App.pieceMap[to]);
  }

  // ── Board decorations ──────────────────────────────────────────────────
  function updateBoardClasses() {
    const legal = new Map();
    if (App.selectedSq && canAct() && !App.busy) {
      for (const item of legalTargetsFrom(App.selectedSq)) {
        legal.set(item.to, item);
      }
    }
    const checkSq = isAtLatestPly() ? App.state?.check_square : "";
    const mine = myPrefix();
    const movable = canAct() && !App.busy;

    App.squares.forEach((el) => {
      const sq = el.dataset.sq;
      const lm = legal.get(sq);
      el.classList.toggle("hl-from", App.hl?.from === sq);
      el.classList.toggle("hl-to", App.hl?.to === sq);
      el.classList.toggle("selected", App.selectedSq === sq);
      el.classList.toggle("user-marked", App.markedSquares.has(sq));
      el.classList.toggle("in-check", !!checkSq && checkSq === sq);
      el.classList.toggle("legal", !!lm);
      el.classList.toggle("legal-capture", !!lm && !!lm.is_capture);
      el.classList.toggle("hover-target", App.hoverSq === sq && !!lm);
      el.classList.toggle("movable", movable && !!App.pieceMap[sq] && App.pieceMap[sq].startsWith(mine));
    });

    App.pieceEls.forEach((el, sq) => {
      el.classList.toggle("selected", sq === App.selectedSq);
    });
  }

  function squareCenterCoords(sq) {
    const [col, row] = viewColRow(sq);
    return [col * 100 + 50, row * 100 + 50];
  }

  const SQ_RE = /^[a-h][1-8]$/;

  function boardGaze(square) {
    if (!SQ_RE.test(square || "")) return [-.6, -.25, "board"];
    const [col, row] = viewColRow(square);
    const [x, y] = [col * 100 + 50, row * 100 + 50];
    const zone = `${row < 4 ? "t" : "b"}${col < 4 ? "l" : "r"}`;
    return [-1 + x / 1050, .85 - y / 470, zone];
  }

  function extractFocusSquares(msg) {
    const text = String(msg?.text || "");
    const squares = [];
    const pushSq = (sq) => {
      if (SQ_RE.test(sq || "") && !squares.includes(sq)) squares.push(sq);
    };
    const tokenRe = /(?:^|[^A-Za-z0-9])(?:O-O-O|0-0-0|O-O|0-0|(?:[KQRBN]?[a-h]?[1-8]?x?)?([a-h][1-8])[+#]?)(?![A-Za-z0-9])/g;
    const castleRank = (() => {
      const recent = [...moves()].reverse().find((m) => /^(?:O-O|O-O-O)/.test(m.san || ""));
      if (recent) return recent.mover === "black" ? "8" : "1";
      return App.state?.user_color === "black" ? "8" : "1";
    })();
    for (const m of text.matchAll(tokenRe)) {
      if (m[1]) {
        pushSq(m[1]);
      } else if (/O-O-O|0-0-0/.test(m[0])) {
        pushSq(`c${castleRank}`);
      } else if (/O-O|0-0/.test(m[0])) {
        pushSq(`g${castleRank}`);
      }
    }
    if (!squares.length) {
      if (/长易位|后翼易位/.test(text)) pushSq(`c${castleRank}`);
      else if (/短易位|王翼易位|王车易位/.test(text)) pushSq(`g${castleRank}`);
    }
    return squares;
  }

  function focusSquareFor(msg) {
    const found = extractFocusSquares(msg);
    if (found.length) return found[found.length - 1];
    return App.userArrows?.at(-1)?.to || App.hintArrow?.to || App.state?.check_square || App.hl?.to;
  }

  function drawSvgArrow(svg, fromSq, toSq, color, opacity = 0.82, width = 18) {
    if (!SQ_RE.test(fromSq || "") || !SQ_RE.test(toSq || "") || fromSq === toSq) return;
    const [x1, y1] = squareCenterCoords(fromSq);
    const [x2, y2] = squareCenterCoords(toSq);
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len = Math.hypot(dx, dy);
    if (len < 1) return;
    const ux = dx / len;
    const uy = dy / len;
    const headLen = 36;
    const endX = x2 - ux * headLen;
    const endY = y2 - uy * headLen;

    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", x1);
    line.setAttribute("y1", y1);
    line.setAttribute("x2", endX);
    line.setAttribute("y2", endY);
    line.setAttribute("stroke", color);
    line.setAttribute("stroke-width", width);
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("opacity", opacity);
    svg.appendChild(line);

    const px = -uy;
    const py = ux;
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poly.setAttribute("points", `${x2},${y2} ${endX + px * 24},${endY + py * 24} ${endX - px * 24},${endY - py * 24}`);
    poly.setAttribute("fill", color);
    poly.setAttribute("opacity", opacity);
    svg.appendChild(poly);
  }

  function moveForHighlight() {
    if (!App.hl) return null;
    const key = App.hl.from + App.hl.to;
    const list = moves();
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].uci.slice(0, 4) === key) return list[i];
    }
    return null;
  }

  function renderArrows() {
    const svg = $("arrowLayer");
    svg.innerHTML = "";
    const hint = App.hintArrow;
    if (hint && isAtLatestPly() && SQ_RE.test(hint.from || "") && SQ_RE.test(hint.to || "")) {
      drawSvgArrow(svg, hint.from, hint.to, "#8fd15c", 0.88, 20);
    }
    const viewedMove = currentViewedMove();
    if (viewedMove && (!isAtLatestPly() || App.state?.review)) {
      const bestUci = viewedMove.best_move_uci || "";
      if (bestUci.length >= 4 && bestUci.slice(0, 4) !== viewedMove.uci.slice(0, 4)) {
        drawSvgArrow(svg, bestUci.slice(0, 2), bestUci.slice(2, 4), "#8fd15c", 0.82, 18);
      }
    }
    for (const a of App.userArrows) {
      drawSvgArrow(svg, a.from, a.to, "#f6b94b", 0.82, 16);
    }
    if (App.rightPreview && App.rightPreview.from !== App.rightPreview.to) {
      drawSvgArrow(svg, App.rightPreview.from, App.rightPreview.to, "#f6b94b", 0.45, 14);
    }
  }

  function renderClsBadge() {
    const badge = $("clsBadge");
    const m = moveForHighlight();
    if (!m || !m.badge || !App.hl?.to) {
      badge.classList.add("hidden");
      App.badgeKey = "";
      return;
    }
    const [c, r] = viewColRow(App.hl.to);
    badge.style.transform = `translate(${c * 100}%, ${r * 100}%)`;
    const key = `${m.ply}:${m.badge}:${App.hl.to}`;
    if (key !== App.badgeKey) {
      App.badgeKey = key;
      badge.innerHTML = "";
      const sp = document.createElement("span");
      sp.style.background = m.color || "#888";
      sp.textContent = m.badge;
      sp.title = `${m.label_zh}（准确度 ${m.accuracy}%）`;
      badge.appendChild(sp);
    }
    badge.classList.remove("hidden");
  }

  function renderMoveInspector() {
    const box = $("moveInspector");
    const viewedMove = currentViewedMove();
    if (!viewedMove) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const badge = $("inspBadge");
    badge.textContent = `${viewedMove.badge} ${viewedMove.label_zh}`;
    badge.style.background = viewedMove.color || "#666";
    // Book/best-class moves lose nothing, so name the engine's pick without implying an error.
    const noLoss = ["book", "best", "brilliant", "great"].includes(viewedMove.classification);
    const bestInfo =
      viewedMove.best_move_san && viewedMove.best_move_san !== viewedMove.san
        ? `，${noLoss ? "引擎首选" : "最佳应是"} ${viewedMove.best_move_san}`
        : "";
    $("inspText").textContent = `第 ${viewedMove.ply} 手 ${viewedMove.san} · 准确度 ${viewedMove.accuracy}%${bestInfo}`;
  }

  /** Full board refresh: position + highlights + arrows + badge + inspector. */
  function renderBoardView(opts = {}) {
    const viewedMove = currentViewedMove();
    if (!opts.keepHighlight) {
      App.hl = viewedMove
        ? { from: viewedMove.uci.slice(0, 2), to: viewedMove.uci.slice(2, 4) }
        : null;
    }
    renderPosition(fenAtPly(App.viewPly), { animate: opts.animate === true });
    updateBoardClasses();
    renderArrows();
    renderClsBadge();
    renderMoveInspector();
  }

  function flashSquare(sq, cls = "flash") {
    const el = [...App.squares.values()].find((n) => n.dataset.sq === sq);
    if (!el) return;
    el.classList.remove("flash", "tap");
    void el.offsetWidth;
    el.classList.add(cls);
    setTimeout(() => el.classList.remove(cls), 460);
  }

  function setBoardBusy(on) {
    $("boardBusy").classList.toggle("hidden", !on);
  }

  function setAiThinking(on) {
    $("aiThinkChip").classList.toggle("hidden", !on);
    $("turnChip").classList.toggle("hidden", on);
    if (!on) renderTurnChip();
  }

  // ── User input: click + drag ───────────────────────────────────────────
  function clearSelection() {
    App.selectedSq = null;
    updateBoardClasses();
  }

  function handleSquareClick(sq) {
    App.userArrows = [];
    App.markedSquares.clear();

    if (!App.state) return;
    if (!isAtLatestPly()) {
      setViewPly(moves().length, { instant: true });
      toast("已回到最新局面，可以继续走棋", "info", 2200);
      return;
    }
    if (App.state.outcome?.over) {
      toast("这盘棋已经下完了，可以复盘或再开一局", "info", 2600);
      return;
    }
    if (App.busy) return;
    if (App.state.turn !== App.state.user_color) {
      toast("现在轮到她了，稍等一下", "info", 2000);
      return;
    }

    if (App.selectedSq) {
      const candidates = legalTargetsFrom(App.selectedSq).filter((m) => m.to === sq);
      if (candidates.length) {
        attemptUserMove(App.selectedSq, sq);
        return;
      }
    }

    const code = App.pieceMap[sq];
    if (code && code.startsWith(myPrefix())) {
      App.selectedSq = App.selectedSq === sq ? null : sq;
      SoundFX.play("select");
    } else {
      App.selectedSq = null;
      flashSquare(sq, "tap"); // the click landed, it just has nothing to select
    }
    updateBoardClasses();
    renderArrows();
  }

  function attemptUserMove(fromSq, toSq) {
    if (!App.state || App.busy) return;
    const candidates = legalTargetsFrom(fromSq).filter((m) => m.to === toSq);
    if (!candidates.length) {
      App.selectedSq = null;
      updateBoardClasses();
      return;
    }
    const promos = candidates.filter((m) => m.promotion);
    if (promos.length > 1) {
      showPromotionModal(fromSq, toSq);
      return;
    }
    submitMove(fromSq, toSq, promos[0]?.promotion || "");
  }

  function showPromotionModal(fromSq, toSq) {
    App.pendingPromo = { from: fromSq, to: toSq };
    const pop = $("promoPopover");
    const grid = $("promoGrid");
    grid.innerHTML = "";
    const prefix = myPrefix();
    for (const p of ["q", "r", "b", "n"]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "promo-choice";
      btn.title = { q: "后", r: "车", b: "象", n: "马" }[p];
      const img = document.createElement("img");
      img.src = SVGS[prefix + p.toUpperCase()];
      img.alt = p;
      btn.appendChild(img);
      btn.addEventListener("click", () => {
        closePromotionModal();
        submitMove(fromSq, toSq, p);
      });
      grid.appendChild(btn);
    }
    pop.classList.remove("hidden");
  }

  function closePromotionModal() {
    App.pendingPromo = null;
    $("promoPopover").classList.add("hidden");
  }

  function onBoardPointerDown(ev) {
    if (ev.target.closest(".promo-popover, .gameover-banner")) return;
    const sq = squareFromEvent(ev);
    if (!sq) return;

    if (ev.button === 2) {
      App.rightDrag = { sq };
      App.rightPreview = { from: sq, to: sq };
      try {
        $("boardOuter").setPointerCapture(ev.pointerId);
      } catch (_) {}
      return;
    }
    if (ev.button !== 0) return;

    App.pointer = {
      id: ev.pointerId,
      sq,
      x: ev.clientX,
      y: ev.clientY,
      dragging: false,
      el: null,
      gx: 0,
      gy: 0,
    };
    try {
      $("boardOuter").setPointerCapture(ev.pointerId);
    } catch (_) {}
  }

  function onBoardPointerMove(ev) {
    if (App.rightDrag && ev.buttons === 2) {
      const over = squareFromEvent(ev);
      if (over && over !== App.rightPreview.to) {
        App.rightPreview = { from: App.rightDrag.sq, to: over };
        renderArrows();
      }
      return;
    }

    const p = App.pointer;
    if (!p || ev.pointerId !== p.id) return;

    if (!p.dragging) {
      if (!canMovePiece(p.sq)) return;
      if (Math.hypot(ev.clientX - p.x, ev.clientY - p.y) < 6) return;
      const el = App.pieceEls.get(p.sq);
      if (!el) return;
      const rect = $("boardOuter").getBoundingClientRect();
      const size = rect.width / 8;
      const [c, r] = viewColRow(p.sq);
      p.gx = ev.clientX - (rect.left + (c + 0.5) * size);
      p.gy = ev.clientY - (rect.top + (r + 0.5) * size);
      p.dragging = true;
      p.el = el;
      el.classList.add("dragging");
      App.selectedSq = p.sq;
      App.userArrows = [];
      App.markedSquares.clear();
      updateBoardClasses();
      renderArrows();
    }

    const rect = $("boardOuter").getBoundingClientRect();
    const size = rect.width / 8;
    const x = ev.clientX - rect.left - p.gx - size / 2;
    const y = ev.clientY - rect.top - p.gy - size / 2;
    p.el.style.transform = `translate(${x}px, ${y}px)`;

    const over = squareFromEvent(ev);
    if (over !== App.hoverSq) {
      App.hoverSq = over;
      updateBoardClasses();
    }
  }

  function onBoardPointerUp(ev) {
    if (ev.button === 2 && App.rightDrag) {
      const start = App.rightDrag.sq;
      const end = squareFromEvent(ev) || start;
      App.rightDrag = null;
      App.rightPreview = null;
      if (start === end) {
        if (App.markedSquares.has(end)) App.markedSquares.delete(end);
        else App.markedSquares.add(end);
      } else {
        const idx = App.userArrows.findIndex((a) => a.from === start && a.to === end);
        if (idx >= 0) App.userArrows.splice(idx, 1);
        else {
          App.userArrows.push({ from: start, to: end });
          if (!App.busy && !App.currentAudio && !App.voiceRequest) {
            App.webActor?.react("watch", { look: boardGaze(end), board: true, delay: 1500 });
          }
        }
      }
      App.idleThinkSec = 0;
      updateBoardClasses();
      renderArrows();
      return;
    }

    const p = App.pointer;
    if (!p || ev.pointerId !== p.id) return;
    App.pointer = null;

    if (p.dragging && p.el) {
      const to = squareFromEvent(ev);
      p.el.classList.remove("dragging");
      App.hoverSq = null;
      const legal = to && to !== p.sq && legalTargetsFrom(p.sq).some((m) => m.to === to);
      if (legal) {
        // Let the piece settle from the drop point straight onto the square.
        setPieceTransform(p.el, p.sq);
        attemptUserMove(p.sq, to);
      } else {
        setPieceTransform(p.el, p.sq);
        App.selectedSq = null;
        updateBoardClasses();
        if (to && to !== p.sq) flashSquare(to);
      }
      return;
    }

    if (ev.button === 0) handleSquareClick(p.sq);
  }

  function onBoardPointerCancel() {
    App.rightDrag = null;
    App.rightPreview = null;
    const p = App.pointer;
    App.pointer = null;
    App.hoverSq = null;
    if (p?.dragging && p.el) {
      p.el.classList.remove("dragging");
      setPieceTransform(p.el, p.sq);
    }
    updateBoardClasses();
    renderArrows();
  }

  // ── Move submission (player slide → server → AI think → AI slide) ───────
  async function submitMove(fromSq, toSq, promotion = "") {
    if (!App.state || App.busy) return;
    const legal = legalTargetsFrom(fromSq).filter((m) => m.to === toSq);
    if (!legal.length) {
      clearSelection();
      return;
    }

    interruptTurn();
    App.busy = true;
    App.selectedSq = null;
    App.hintArrow = null;
    App.userArrows = [];
    App.markedSquares.clear();
    const seq = App.gameSeq;
    const n0 = moves().length;
    const isCapture = legal.some((m) => m.is_capture);
    const look = boardGaze(toSq);
    App.webActor?.react(isCapture ? "serious" : "thinking", {look, board:true, delay:1600});

    setBoardBusy(true);
    setAiThinking(false);
    let finishMove;
    const landed = new Promise(resolve => { finishMove = resolve; });

    // 1) Player's own piece slides right away.
    const trace = startTiming("move");
    slidePiece(fromSq, toSq);
    App.hl = { from: fromSq, to: toSq };
    updateBoardClasses();
    renderArrows();
    renderClsBadge();
    playMoveSoundSoon({ is_capture: isCapture, gives_check: false });

    try {
      const res = await apiPost("/api/game/move", {
        from: fromSq,
        to: toSq,
        promotion,
        clocks: { white: App.clocks.white, black: App.clocks.black },
      });
      if (seq !== App.gameSeq) return;
      const st = res.state;
      const fresh = (st.moves || []).slice(n0);
      const userRec = fresh[0] || null;
      const aiRec = fresh[1] || null;
      const mood = st.table_mood;
      if (mood?.notice) App.webActor?.react(mood.notice, {look, board:true});
      // Start writing her line right away so it is ready when her piece lands.
      if (st.has_pending_commentary) triggerAsyncCommentary(landed, trace);

      // 2) Fix up the position after the player's move (castling rook,
      //    en-passant capture, promotion swap) and show it in the move list.
      if (userRec) {
        await sleep(MOVE_MS);
        if (seq !== App.gameSeq) return;
        renderPosition(userRec.fen_after, { animate: true });
        App.hl = { from: userRec.uci.slice(0, 2), to: userRec.uci.slice(2, 4) };
        App.state = {
          ...st,
          moves: (st.moves || []).slice(0, n0 + 1),
          fen: userRec.fen_after,
          chat_history: mergeChatHistory(st.chat_history, App.state.chat_history),
        };
        App.viewPly = n0 + 1;
        updateBoardClasses();
        renderClsBadge();
        renderMoveInspector();
        renderEvalBar();
        renderMovesTable();
      }

      // 3) The girl thinks, then her piece travels.
      if (aiRec) {
        setAiThinking(true);
        App.clockTurn = st.ai_color;
        await sleep(AI_THINK_MS);
        if (seq !== App.gameSeq) return;
        setAiThinking(false);
        if (App.webActor) {
          const reply = mood ? mood.reply || "watch" : aiRec.gives_check || aiRec.is_capture ? "kime" : "nod";
          App.webActor.react(reply,
            {look:boardGaze(aiRec.uci.slice(2,4)), board:true, delay:1250});
        }
        renderPosition(aiRec.fen_after, {
          animate: true,
          from: aiRec.uci.slice(0, 2),
          to: aiRec.uci.slice(2, 4),
        });
        App.hl = { from: aiRec.uci.slice(0, 2), to: aiRec.uci.slice(2, 4) };
        updateBoardClasses();
        renderArrows();
        playMoveSoundSoon(aiRec);
        await sleep(MOVE_MS + 60);
        if (seq !== App.gameSeq) return;
        renderClsBadge();
      }

      trace.mark("landed");
      const wasActiveDrill = App.state?.drill?.status === "active";
      App.clocks[App.state.user_color] += App.clocks.inc || 0;
      App.clockTurn = null;
      applyState(st, { snapToEnd: true, mergeChat: true });
      if (wasActiveDrill && st.drill?.status === "solved") {
        toast(`🎯 错题攻克！漂亮地走出了 ${st.drill.played_san}`, "success", 3800);
        if (App.activeTab === "archive") refreshArchivePanel();
      } else if (wasActiveDrill && st.drill?.status === "missed") {
        toast("💡 这一步仍有破绽，可点「悔棋一步」再试一次", "warn", 3800);
      }
      if (st.outcome?.over) {
        SoundFX.play("end");
        refreshCharactersCatalog();
        if (App.activeTab === "archive") refreshArchivePanel();
      }
    } catch (err) {
      App.webActor?.idle();
      toast(err.message || "走棋失败", "error");
      renderBoardView({ animate: false });
    } finally {
      finishMove();
      App.busy = false;
      App.clockTurn = null;
      setBoardBusy(false);
      setAiThinking(false);
      updateBoardClasses();
    }
  }

  function interruptTurn() {
    App.commentarySeq++;
    App.webActor?.idle();
    $("thinkingDots").classList.add("hidden");
    stopCurrentAudio();
  }

  function startTiming(kind) {
    const start = performance.now();
    const record = {kind};
    const history = App.voiceTimings ??= [];
    history.push(record);
    if (history.length > 20) history.shift();
    return {record, mark(key) { record[key] ??= Math.round(performance.now() - start); }};
  }

  async function triggerAsyncCommentary(landed, trace = startTiming("commentary")) {
    const dots = $("thinkingDots");
    const seq = ++App.commentarySeq;
    dots.classList.remove("hidden");
    try {
      trace.mark("commentaryStart");
      const res = await apiPost("/api/game/commentary");
      trace.mark("commentaryEnd");
      if (seq !== App.commentarySeq || !res.message || !App.state) return;

      // Prefetch TTS audio & pre-decode 25Hz lip-sync levels while the board move animation
      // is still in flight, without revealing subtitle or audio before `landed` resolves.
      let prefetched = null;
      const character = App.state.character;
      const speech = App.voice.enabled && App.voice.available ? speechTextFor(res.message) : "";
      if (landed && speech) {
        const vSeq = stopCurrentAudio();
        const promise = fetchDecodedVoice(
          "/api/tts/speak",
          { text: speech, character },
          { seq: vSeq, trace }
        );
        promise.catch(() => {});
        prefetched = { seq: vSeq, character, speech, promise };
      }

      // Generate during the slide, but never comment on an unrevealed move.
      if (landed) await landed;
      if (seq !== App.commentarySeq || !App.state) return;
      App.state.chat_history = mergeChatHistory(App.state.chat_history, [res.message]);
      if (res.relationship) App.state.relationship = res.relationship;
      renderCompanionStage(trace, prefetched);
    } catch (_) {
      /* commentary is optional */
    } finally {
      if (seq === App.commentarySeq) dots.classList.add("hidden");
    }
  }

  /** Keep messages that finished arriving after the state snapshot was taken. */
  function mergeChatHistory(incoming, existing) {
    const base = Array.isArray(incoming) ? incoming.slice() : [];
    const seen = new Set(base.map((m) => m && m.id));
    for (const m of Array.isArray(existing) ? existing : []) {
      if (m && m.id != null && !seen.has(m.id)) {
        base.push(m);
        seen.add(m.id);
      }
    }
    base.sort((a, b) => (a.id || 0) - (b.id || 0));
    return base;
  }

  // ── Full UI state sync ─────────────────────────────────────────────────
  function applyState(state, opts = {}) {
    if (App.state?.character !== state.character) stopCurrentAudio();
    const prevMoveCount = App.state?.moves?.length || 0;
    if (opts.mergeChat && App.state) {
      state.chat_history = mergeChatHistory(state.chat_history, App.state.chat_history);
    }
    App.state = state;
    App.webActor?.select(state.character, state.costume);
    App.webActor?.setMood(state.table_mood);

    const accent = state.persona?.accent_color || "#8fa2d8";
    document.documentElement.style.setProperty("--girl", accent);

    if (opts.autoFlip) App.flipped = state.user_color === "black";
    if (opts.resetClock) {
      parseTimeControl(state.time_control);
      if (state.clocks && (state.moves || []).length > 0) {
        if (typeof state.clocks.white === "number") App.clocks.white = state.clocks.white;
        if (typeof state.clocks.black === "number") App.clocks.black = state.clocks.black;
      }
      App.timeoutInFlight = false;
      App.lowTimeWarned = !App.clocks.unlimited && App.clocks[state.user_color] <= 20;
    }
    App.idleThinkSec = 0;
    if (typeof opts.viewPly === "number") App.viewPly = opts.viewPly;
    else if (opts.snapToEnd || App.viewPly >= prevMoveCount) App.viewPly = moves().length;

    $("engineBadge").textContent = state.engine_name || "Stockfish";
    $("openingBadge").textContent = `${state.opening?.eco || "A00"} ${state.opening?.name_zh || "标准开局"}`;

    layoutSquares();
    repositionAllPieces();
    renderPlayerBars();
    renderBoardView({ animate: false });
    renderEvalBar();
    renderMovesTable();
    renderDrillBanner();
    renderCompanionStage();
    renderGameOverBanner();
    renderTurnChip();

    if (state.review) {
      renderReviewPanel(state.review);
    } else {
      $("reviewEmptyState").classList.remove("hidden");
      $("reviewContent").classList.add("hidden");
    }
  }

  /** Play the opening move the girl already made on the server (if any). */
  async function animateOpeningMoveIfAny() {
    const list = moves();
    if (!list.length) return;
    const last = list[list.length - 1];
    if (last.mover !== App.state.ai_color) return;
    const seq = App.gameSeq;
    App.busy = true;
    setBoardBusy(true);
    setAiThinking(true);
    try {
      await sleep(480);
      if (seq !== App.gameSeq) return;
      setAiThinking(false);
      App.viewPly = list.length;
      App.hl = { from: last.uci.slice(0, 2), to: last.uci.slice(2, 4) };
      renderPosition(last.fen_after, { animate: true, from: App.hl.from, to: App.hl.to });
      updateBoardClasses();
      renderArrows();
      renderEvalBar();
      renderMovesTable();
      playMoveSoundSoon(last);
      await sleep(MOVE_MS + 60);
      if (seq !== App.gameSeq) return;
      renderClsBadge();
    } finally {
      App.busy = false;
      setBoardBusy(false);
      setAiThinking(false);
    }
  }

  function renderTurnChip() {
    const chip = $("turnChip");
    if (!chip || !App.state) return;
    const s = App.state;
    const pName = s.persona?.display_name || "少女";
    chip.classList.remove("waiting", "over");
    if (s.outcome?.over) {
      chip.textContent = "对局结束";
      chip.classList.add("over");
    } else if (s.turn === s.user_color) {
      chip.textContent = "轮到你走棋";
    } else {
      chip.textContent = `轮到${pName}`;
      chip.classList.add("waiting");
    }
  }

  function renderPlayerBars() {
    const s = App.state;
    if (!s) return;
    const p = s.persona;
    const topColor = App.flipped ? "white" : "black";
    const botColor = App.flipped ? "black" : "white";
    const topIsAi = topColor === s.ai_color;

    const lastAssistant = [...(s.chat_history || [])].reverse().find((m) => m.role === "assistant");
    const act = lastAssistant?.action || "smile";
    const girlAvatarUrl = `/api/avatar/${s.character}?action=${encodeURIComponent(act)}`;

    const mat = s.material || {};
    const wCap = pieceTextIcons(mat.captured_by_white);
    const bCap = pieceTextIcons(mat.captured_by_black);
    const wAdv = mat.white_material_adv > 0 ? `+${mat.white_material_adv}` : "";
    const bAdv = mat.black_material_adv > 0 ? `+${mat.black_material_adv}` : "";

    const fill = (isTop, isAi) => {
      const bar = $(isTop ? "topPlayerBar" : "bottomPlayerBar");
      const img = $(isTop ? "topAvatarImg" : "bottomAvatarImg");
      const glyph = $(isTop ? "topUserGlyph" : "bottomUserGlyph");
      const name = $(isTop ? "topPlayerName" : "bottomPlayerName");
      const elo = $(isTop ? "topPlayerElo" : null);
      const chip = $(isTop ? "topStyleChip" : null);
      if (isAi) {
        img.classList.remove("hidden");
        img.src = girlAvatarUrl;
        if (glyph) glyph.classList.add("hidden");
        name.textContent = p.display_name;
        if (elo) {
          elo.textContent = s.effective_elo;
          elo.classList.remove("hidden");
        }
        if (chip) {
          chip.textContent = p.style_title;
          chip.classList.remove("hidden");
        }
      } else {
        img.classList.add("hidden");
        if (glyph) glyph.classList.remove("hidden");
        name.textContent = "你";
        if (elo) {
          elo.textContent = "";
          elo.classList.add("hidden");
        }
        if (chip) {
          chip.textContent = "";
          chip.classList.add("hidden");
        }
      }
      $(isTop ? "topCaptured" : "bottomCaptured").textContent = isTop
        ? topColor === "white" ? wCap : bCap
        : botColor === "white" ? wCap : bCap;
      $(isTop ? "topMaterialAdv" : "bottomMaterialAdv").textContent = isTop
        ? topColor === "white" ? wAdv : bAdv
        : botColor === "white" ? wAdv : bAdv;
      return bar;
    };

    fill(true, topIsAi);
    fill(false, !topIsAi);

    updateClockDisplay();
  }

  function renderEvalBar() {
    const bar = $("evalBar");
    bar.classList.toggle("hidden", !App.showEvalBar);
    if (!App.state) return;

    const viewed = currentViewedMove();
    const wPct = viewed ? viewed.white_win_pct : App.state.eval?.white_win_pct ?? 50;
    const txt = viewed ? viewed.eval_text : App.state.eval?.eval_text ?? "0.0";

    const blackHeight = App.flipped ? wPct : 100 - wPct;
    $("evalBlackFill").style.height = `${Math.max(3, Math.min(97, blackHeight))}%`;
    const lbl = $("evalScoreLabel");
    lbl.textContent = txt;
    lbl.classList.toggle("black-adv", wPct < 50);
  }

  function renderCompanionStage(trace, prefetched = null) {
    const s = App.state;
    if (!s) return;
    const p = s.persona;
    const rel = s.relationship || {};
    const assistantMessages = (s.chat_history || []).filter((m) => m.role === "assistant" && String(m.text || "").trim());
    const latestMsg = assistantMessages.at(-1) || null;
    const keyFor = (msg) => msg ? `${msg.id ?? ""}:${msg.text || ""}` : "";
    let subtitleIndex = assistantMessages.findIndex((m) => keyFor(m) === App.subtitleKey);
    if (subtitleIndex < 0 && latestMsg) {
      subtitleIndex = assistantMessages.length - 1;
      App.subtitleKey = keyFor(latestMsg);
    }
    $("stageCharName").textContent = p.display_name;
    $("stageBandName").textContent = p.band_name;
    $("relAffection").textContent = rel.affection ?? 50;
    $("relAffLabel").textContent = rel.affection_label || "普通";
    $("relTrust").textContent = rel.trust ?? 50;
    $("relMood").textContent = s.table_mood?.label || rel.mood_label || "平静";

    // The stage is a render() of server state, which runs on every applyState(). Only
    // re-run the galgame line when this is actually a NEW assistant message; otherwise
    // a chess-clock tick or a re-render would restart the typewriter mid-sentence.
    const latestKey = keyFor(latestMsg);
    let msgKey = keyFor(subtitleIndex >= 0 ? assistantMessages[subtitleIndex] : null);
    if (latestKey && latestKey !== App.lastPresentedKey) {
      App.lastPresentedKey = latestKey;
      App.subtitleKey = latestKey;
      App.subtitleExpanded = false;
      subtitleIndex = assistantMessages.length - 1;
      galPresentLine(latestMsg, s.character, trace, prefetched);
      App.renderedSubtitleKey = latestKey;
    } else if (!msgKey && App.lastPresentedKey) {
      App.lastPresentedKey = "";
      App.renderedSubtitleKey = "";
      galCancelTypewrite();
      stopCurrentAudio();
      $("latestSpeechText").textContent = "";
    }

    // Resolve after the new-message check, which may have selected the last message.
    const currentMsg = subtitleIndex >= 0 ? assistantMessages[subtitleIndex] : null;
    msgKey = keyFor(currentMsg);
    if (msgKey && msgKey !== App.renderedSubtitleKey) {
      galCancelTypewrite();
      stopCurrentAudio();
      $("latestSpeechText").textContent = currentMsg.text || "";
      App.renderedSubtitleKey = msgKey;
    }

    // Japanese is an optional subtitle layer, independent of the voice setting.
    const sub = $("latestSpeechSub");
    const japanese = currentMsg?.speech_language === "Japanese" ? String(currentMsg.speech || "").trim() : "";
    if (sub) {
      sub.textContent = japanese;
      sub.classList.toggle("hidden", !japanese || !App.subtitleExpanded);
    }
    const jaButton = $("btnToggleJapanese");
    jaButton.disabled = !japanese;
    jaButton.classList.toggle("active", App.subtitleExpanded && !!japanese);
    jaButton.setAttribute("aria-expanded", String(App.subtitleExpanded && !!japanese));
    jaButton.textContent = App.subtitleExpanded && japanese ? "日⌃" : "日⌄";
    jaButton.title = japanese ? (App.subtitleExpanded ? "收起日语字幕" : "展开日语字幕") : "这段没有日语字幕";
    $("subtitlePosition").textContent = `${Math.max(0, subtitleIndex + 1)} / ${assistantMessages.length || 1}`;
    $("btnSubtitlePrev").disabled = subtitleIndex <= 0;
    $("btnSubtitleNext").disabled = subtitleIndex < 0 || subtitleIndex >= assistantMessages.length - 1;
    $("btnReplaySubtitle").disabled = !currentMsg;


  }

  function renderMovesTable() {
    const tbody = $("movesTableBody");
    const emptyHint = $("emptyMovesHint");
    tbody.innerHTML = "";
    const list = moves();
    emptyHint.classList.toggle("hidden", list.length > 0);
    $("plyIndicator").textContent = `第 ${App.viewPly} / ${list.length} 手`;

    let activeCell = null;
    for (let i = 0; i < list.length; i += 2) {
      const tr = document.createElement("tr");
      const numTd = document.createElement("td");
      numTd.textContent = `${Math.floor(i / 2) + 1}.`;
      tr.appendChild(numTd);

      for (const offset of [0, 1]) {
        const m = list[i + offset];
        const td = document.createElement("td");
        if (m) {
          td.className = `move-cell ${App.viewPly === m.ply ? "active-ply" : ""}`;
          td.textContent = m.san;
          if (m.badge) {
            const tag = document.createElement("span");
            tag.className = "mini-cls-tag";
            tag.style.background = m.color || "#666";
            tag.textContent = m.badge;
            tag.title = `${m.label_zh}（准确度 ${m.accuracy}%）`;
            td.appendChild(tag);
          }
          td.addEventListener("click", () => setViewPly(m.ply));
          if (App.viewPly === m.ply) activeCell = td;
        }
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    const wrap = $("movesTableWrap");
    if (activeCell) {
      const top = activeCell.offsetTop - wrap.clientHeight / 2 + activeCell.offsetHeight;
      wrap.scrollTo({ top: Math.max(0, top), behavior: reducedMotion ? "auto" : "smooth" });
    } else if (App.viewPly === 0) {
      wrap.scrollTop = 0;
    }
  }

  function renderReviewPanel(rev) {
    $("reviewEmptyState").classList.add("hidden");
    $("reviewContent").classList.remove("hidden");

    const s = App.state;
    const pName = s?.persona?.display_name || "AI 少女";
    const wName = s?.user_color === "white" ? "你（白方）" : `${pName}（白方）`;
    const bName = s?.user_color === "black" ? "你（黑方）" : `${pName}（黑方）`;

    $("revWhiteName").textContent = wName;
    $("revBlackName").textContent = bName;
    $("revWhiteAcc").textContent = `${rev.white.accuracy}%`;
    $("revBlackAcc").textContent = `${rev.black.accuracy}%`;
    $("revWhiteElo").textContent = rev.white.estimated_elo;
    $("revBlackElo").textContent = rev.black.estimated_elo;

    const fmtPh = (ph) =>
      `开局 ${ph.opening ?? "--"}% · 中盘 ${ph.middlegame ?? "--"}% · 残局 ${ph.endgame ?? "--"}%`;
    $("revWhitePhases").textContent = fmtPh(rev.white.phases || {});
    $("revBlackPhases").textContent = fmtPh(rev.black.phases || {});

    const svg = $("evalChartSvg");
    svg.innerHTML = "";
    const tl = rev.timeline || [];
    const W = 420;
    const H = 110;

    const mid = document.createElementNS("http://www.w3.org/2000/svg", "line");
    mid.setAttribute("x1", 0);
    mid.setAttribute("y1", H / 2);
    mid.setAttribute("x2", W);
    mid.setAttribute("y2", H / 2);
    mid.setAttribute("stroke", "#59607a");
    mid.setAttribute("stroke-dasharray", "4,3");
    svg.appendChild(mid);

    if (tl.length > 0) {
      const pts = [`0,${H / 2}`];
      tl.forEach((m, idx) => {
        const x = ((idx + 1) / tl.length) * W;
        const y = H - (Math.max(2, Math.min(98, m.white_win_pct)) / 100) * H;
        pts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
      });
      const area = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
      area.setAttribute("points", `0,${H} ${pts.join(" ")} ${W},${H}`);
      area.setAttribute("fill", "rgba(241, 239, 233, 0.2)");
      svg.appendChild(area);

      const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      poly.setAttribute("points", pts.join(" "));
      poly.setAttribute("fill", "none");
      poly.setAttribute("stroke", "#8fd15c");
      poly.setAttribute("stroke-width", "2.6");
      poly.setAttribute("stroke-linejoin", "round");
      svg.appendChild(poly);

      tl.forEach((m, idx) => {
        if (!m.is_key_moment) return;
        const x = ((idx + 1) / tl.length) * W;
        const y = H - (Math.max(2, Math.min(98, m.white_win_pct)) / 100) * H;
        const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        c.setAttribute("cx", x);
        c.setAttribute("cy", y);
        c.setAttribute("r", "4.5");
        c.setAttribute("fill", m.color || "#fff");
        c.setAttribute("stroke", "#161920");
        c.setAttribute("stroke-width", "1.5");
        svg.appendChild(c);
      });

      svg.onclick = (ev) => {
        const rect = svg.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        const ply = Math.max(1, Math.min(tl.length, Math.round(ratio * tl.length)));
        setViewPly(ply, { instant: true });
        switchSidebarTab("play");
      };
    }

    const metaMap = s?.classification_meta || {};
    const tbody = $("clsSummaryBody");
    tbody.innerHTML = "";
    for (const key of CLASS_ORDER) {
      const meta = metaMap[key] || { badge: "", label_zh: key, color: "#888" };
      const wc = rev.white.counts?.[key] ?? 0;
      const bc = rev.black.counts?.[key] ?? 0;
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><b style="color:${wc ? meta.color : "#7b8094"}">${wc}</b></td>
        <td>
          <span class="cls-row-label">
            <span class="mini-cls-tag" style="background:${meta.color};margin-left:0">${meta.badge}</span>
            <span>${meta.label_zh}</span>
          </span>
        </td>
        <td><b style="color:${bc ? meta.color : "#7b8094"}">${bc}</b></td>
      `;
      tbody.appendChild(tr);
    }

    const kmList = $("keyMomentsList");
    kmList.innerHTML = "";
    const kms = rev.key_moments || [];
    if (!kms.length) {
      kmList.innerHTML = `<div class="modal-tip">这盘棋双方都下得挺稳，没有出现大的漏着。</div>`;
    } else {
      for (const m of kms) {
        const row = document.createElement("div");
        row.className = "km-item";
        const left = document.createElement("div");
        left.className = "km-left";
        left.innerHTML = `
          <span class="cls-pill" style="background:${m.color}">${m.badge} ${m.label_zh}</span>
          <span>第 ${m.ply} 手 <b>${m.san}</b>（${m.eval_text}）</span>
        `;
        left.onclick = () => {
          setViewPly(m.ply, { instant: true });
          switchSidebarTab("play");
        };

        const btns = document.createElement("div");
        btns.className = "km-btns";
        const bCoach = document.createElement("button");
        bCoach.className = "tiny-btn";
        bCoach.textContent = "👩‍🏫 讲解";
        bCoach.onclick = () => askGirlCoachMove(m.ply, bCoach);

        const bRetry = document.createElement("button");
        bRetry.className = "tiny-btn warn";
        bRetry.textContent = "🔄 重下";
        bRetry.onclick = () => retryFromPly(m.ply, bRetry);

        btns.appendChild(bCoach);
        btns.appendChild(bRetry);
        row.appendChild(left);
        row.appendChild(btns);
        kmList.appendChild(row);
      }
    }
  }

  function renderGameOverBanner() {
    const banner = $("gameOverBanner");
    const out = App.state?.outcome;
    if (!out || !out.over) {
      banner.classList.add("hidden");
      return;
    }
    const pName = App.state.persona?.display_name || "少女";
    let kicker = "对局结束";
    let title = "和棋";
    if (out.winner === App.state.user_color) {
      kicker = "胜利";
      title = "你赢下了这盘棋";
    } else if (out.winner === App.state.ai_color) {
      kicker = "惜败";
      title = `${pName} 获胜`;
    }
    $("gameOverKicker").textContent = kicker;
    $("gameOverTitle").textContent = title;
    $("gameOverSub").textContent = `${out.result} · ${out.reason_zh}`;
    banner.classList.remove("hidden");
  }

  function linePerformance(msg, trace = startTiming("replay")) {
    const length = [...String(msg.text || "")].length;
    const squares = extractFocusSquares(msg);
    const mainLook = boardGaze(squares.length ? squares[squares.length - 1] : focusSquareFor(msg));
    const leadLook = squares.length >= 2 ? boardGaze(squares[0]) : mainLook;
    return {
      trace,
      lead: msg.lead_action || "",
      action: msg.action || "smile",
      leadLook,
      look: mainLook,
      duration: Math.max(2.5, Math.min(8, length * galPerCharMs(msg.text) / 1000 + 1.2)),
    };
  }

  async function fetchDecodedVoice(path, payload, { seq, trace = null, onSample = null } = {}) {
    const request = new AbortController();
    App.voiceRequest = request;
    try {
      trace?.mark("request");
      const resp = await fetch(path, {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error(`语音服务暂不可用 (${resp.status})`);
      const blob = await resp.blob();
      if (trace) {
        trace.mark("response");
        const source = resp.headers.get("X-Audio-Source");
        trace.record.source = ["cache", "synthesis", "offline", "local"].includes(source) ? source : "unknown";
      }
      if (!blob.size || seq !== App.voiceSeq || payload.character !== App.state?.character) return null;
      const spoken = resp.headers.get("X-Speech-Text");
      if (onSample && spoken) {
        try { onSample(decodeURIComponent(escape(atob(spoken)))); } catch (_) {}
      }
      trace?.mark("decodeStart");
      const levels = App.webActor ? await voiceLevels(blob).catch(() => []) : [];
      trace?.mark("decodeEnd");
      if (seq !== App.voiceSeq || payload.character !== App.state?.character) return null;
      return { blob, levels, seq, character: payload.character };
    } catch (err) {
      if (seq === App.voiceSeq) throw err;
      return null;
    } finally {
      if (App.voiceRequest === request) App.voiceRequest = null;
    }
  }

  async function requestVoice(path, payload, { onSample, line = null } = {}) {
    const seq = stopCurrentAudio();
    if (line) App.webActor?.present(line, null, [], true);
    const decoded = await fetchDecodedVoice(path, payload, { seq, trace: line?.trace, onSample });
    if (!decoded) return;
    await playDecodedAudio(decoded, line);
  }

  function playGirlVoiceDirect(text, character, line) {
    return requestVoice("/api/tts/speak", { text, character }, { line });
  }

  function stopCurrentAudio() {
    App.voiceSeq++;
    App.voiceRequest?.abort();
    App.voiceRequest = null;
    App.currentAudio?.dispose();
    App.currentAudio = null;
    App.webActor?.cancelLine();
    return App.voiceSeq;
  }

  async function voiceLevels(blob) {
    // Decode locally; this doesn't require the browser's audio output to be unlocked.
    const ctx = new OfflineAudioContext(1, 1, 24000);
    const pcm = await ctx.decodeAudioData(await blob.arrayBuffer());
    const samples = pcm.getChannelData(0);
    const stride = Math.round(pcm.sampleRate * 0.04);
    const levels = [];
    for (let i = 0; i < samples.length && levels.length < 7500; i += stride) {
      const end = Math.min(samples.length, i + stride);
      let power = 0;
      for (let j = i; j < end; j++) power += samples[j] * samples[j];
      levels.push(Math.sqrt(power / (end - i)));
    }
    const sorted = [...levels].sort((a, b) => a - b);
    const peak = Math.max(0.025, sorted[Math.floor(levels.length * 0.95)] || 0);
    // A little gain makes short Japanese syllables legible on small portrait windows.
    return levels.map((v) => v < 0.003 ? 0 : Math.min(100, Math.round(150 * v / peak)));
  }

  async function playDecodedAudio(decoded, line) {
    const { blob, levels, seq, character } = decoded || {};
    if (!blob || seq !== App.voiceSeq || character !== App.state?.character) return;
    const url = URL.createObjectURL(blob);
    const audio = new Audio();
    audio.volume = App.voice.volume;
    if (blob.type === 'audio/wav') audio.defaultPlaybackRate = audio.playbackRate = App.voice.speed;
    App.currentAudio = audio;
    let speaking = false, disposed = false;
    const silence = () => {
      if (speaking && character === App.state?.character) App.webActor?.idle();
      speaking = false;
    };
    audio.onplaying = audio.onseeked = event => {
      if (event.type === "playing") line?.trace.mark("playing");
      if (speaking || disposed || seq !== App.voiceSeq || audio.paused ||
          audio.seeking || audio.readyState < 3) return;
      speaking = true;
      App.webActor?.present(line || linePerformance({text:""}), audio, levels);
    };
    audio.onwaiting = audio.onpause = audio.onseeking = silence;
    audio.dispose = () => {
      if (disposed) return;
      disposed = true;
      silence();
      audio.onplaying = audio.onseeked = audio.onended = audio.onerror = null;
      audio.onwaiting = audio.onpause = audio.onseeking = null;
      audio.pause();
      // Cancel pending media reads before revoking the URL, including blocked autoplay.
      audio.removeAttribute("src");
      audio.load();
      URL.revokeObjectURL(url);
      if (App.currentAudio === audio) App.currentAudio = null;
    };
    audio.onended = audio.onerror = audio.dispose;
    try {
      audio.src = url;
      await audio.play();
    } catch (err) {
      audio.dispose();
      if (seq === App.voiceSeq) throw err;
    }
  }

  /** What the voice should say: the Japanese line when that language is selected. */
  function speechTextFor(msg) {
    if (!msg) return "";
    if (App.voice.language === "Japanese") return String(msg.speech || "").trim();
    return String(msg.text || "").trim();
  }

  // Start the subtitle immediately. Only audio playback can open the mouth.
  const GAL = { active: null, rafId: 0, reduced: false };

  function galIsReduced() {
    return GAL.reduced || reducedMotion;
  }

  /** Milliseconds per character, tuned so a short line does not crawl. */
  function galPerCharMs(text) {
    const n = Math.max(1, [...text].length);
    // Japanese/Chinese glyphs carry more information than latin, so they tick faster.
    const cjk = (text.match(/[\u3040-\u30ff\u3400-\u9fff]/g) || []).length;
    const ratio = cjk / n;
    const base = 54 - ratio * 18; // 54ms latin-ish, ~36ms cjk
    const speed = Math.max(0.5, Math.min(2, Number(App.voice.speed) || 1));
    return Math.max(16, base / speed);
  }

  function galResetSubtitle(msg) {
    const bubble = $("latestSpeechBubble");
    if (bubble) bubble.classList.remove("typing", "typing-done");
    const el = $("latestSpeechText");
    if (el) el.textContent = "";
    return el;
  }

  /**
   * Type `text` out at `perCharMs`, optionally rescaling as `remainingMs` shrinks.
   * Resolves once the full string is on screen.
   */
  function galTypewrite(text, opts = {}) {
    const el = $("latestSpeechText");
    const bubble = $("latestSpeechBubble");
    return new Promise((resolve) => {
      if (!el) return resolve();
      const chars = [...String(text || "")];
      if (galIsReduced()) {
        el.textContent = String(text || "");
        opts.trace?.mark("subtitle");
        if (bubble) bubble.classList.add("typing-done");
        return resolve();
      }
      if (bubble) bubble.classList.add("typing");
      let i = 0;
      let last = performance.now();
      const per = Math.max(12, opts.perCharMs || galPerCharMs(text));
      const token = (GAL.active = { token: Symbol("gal"), startedAt: last });
      const finish = () => {
        el.textContent = String(text || "");
        opts.trace?.mark("subtitle");
        if (bubble) {
          bubble.classList.remove("typing");
          bubble.classList.add("typing-done");
        }
        GAL.active = null;
        resolve();
      };
      const tick = (now) => {
        if (!GAL.active || GAL.active.token !== token.token) return resolve(); // superseded
        const dt = now - last;
        last = now;
        const budget = dt / per;
        i = Math.min(chars.length, i + budget);
        const shown = Math.floor(i);
        el.textContent = chars.slice(0, shown).join("");
        if (shown) opts.trace?.mark("subtitle");
        if (shown >= chars.length) return finish();
        GAL.rafId = requestAnimationFrame(tick);
      };
      GAL.rafId = requestAnimationFrame(tick);
      // Safety net: never leave a half-typed line if rAF stalls (background tab).
      setTimeout(() => {
        if (GAL.active && GAL.active.token === token.token) {
          if (i < chars.length) finish();
        }
      }, chars.length * per + 2500);
    });
  }

  /** Cancel any in-flight typewriter. */
  function galCancelTypewrite() {
    if (GAL.rafId) cancelAnimationFrame(GAL.rafId);
    GAL.rafId = 0;
    GAL.active = null;
  }

  /**
   * Play one girl line in galgame style: subtitle + portrait acting immediately,
   * audio and lip-sync layered on as soon as the voice is available.
   */
  function galPresentLine(msg, character, trace = startTiming("dialogue"), prefetched = null) {
    if (!msg) return;
    const text = String(msg.text || "").trim();
    if (!text) return;
    const line = linePerformance(msg, trace);
    const reusePrefetch = Boolean(
      prefetched &&
      prefetched.seq === App.voiceSeq &&
      prefetched.character === character
    );
    galCancelTypewrite();
    if (!reusePrefetch) stopCurrentAudio();
    galResetSubtitle();
    galTypewrite(text, {trace});
    const speech = App.voice.enabled && App.voice.available && speechTextFor(msg);
    if (!speech) {
      if (reusePrefetch) stopCurrentAudio();
      if (character === App.state?.character) App.webActor?.present(line);
      return;
    }
    const playPromise = reusePrefetch
      ? (async () => {
          App.webActor?.present(line, null, [], true);
          const decoded = await prefetched.promise;
          if (!decoded) return;
          await playDecodedAudio(decoded, line);
        })()
      : playGirlVoiceDirect(speech, character, line);
    playPromise.catch((err) => {
      if (character === App.state?.character) App.webActor?.present(line);
      toast(err.name === "NotAllowedError" ? "浏览器已暂停自动播放，可点击复读" :
        "这句语音未能播放，可点击复读", "warn", 3000);
    });
  }

  // ── Chess clocks ───────────────────────────────────────────────────────
  function updateClockDisplay() {
    if (!App.state) return;
    const topColor = App.flipped ? "white" : "black";
    const botColor = App.flipped ? "black" : "white";
    const topEl = $("topClock");
    const botEl = $("bottomClock");
    topEl.textContent = formatClock(App.clocks[topColor], App.clocks.unlimited);
    botEl.textContent = formatClock(App.clocks[botColor], App.clocks.unlimited);
    const activeTurn = App.state.outcome?.over ? "" : App.clockTurn || App.state.turn;
    topEl.classList.toggle("active-clock", activeTurn === topColor);
    botEl.classList.toggle("active-clock", activeTurn === botColor);
    topEl.classList.toggle("low-clock", !App.clocks.unlimited && App.clocks[topColor] <= 30);
    botEl.classList.toggle("low-clock", !App.clocks.unlimited && App.clocks[botColor] <= 30);
  }

  async function handleClockTimeout(side) {
    if (App.timeoutInFlight || !App.state || App.state.outcome?.over || App.clocks.unlimited) return;
    App.timeoutInFlight = true;
    const seq = App.gameSeq;
    try {
      interruptTurn();
      closePromotionModal();
      clearSelection();
      const res = await apiPost("/api/game/timeout", {
        side,
        clocks: { white: App.clocks.white, black: App.clocks.black },
      });
      if (seq !== App.gameSeq) return;
      SoundFX.play("end");
      applyState(res.state, { snapToEnd: true, mergeChat: true });
      refreshCharactersCatalog();
      if (App.activeTab === "archive") refreshArchivePanel();
      if (res.state.has_pending_commentary) triggerAsyncCommentary();
    } catch (_) {
      /* ignore transient race if game just ended */
    } finally {
      App.timeoutInFlight = false;
    }
  }

  function startClockLoop() {
    if (App.clockTimer) clearInterval(App.clockTimer);
    App.clockTimer = setInterval(() => {
      if (!App.state || App.state.outcome?.over) return;
      if (moves().length > 0 && !App.clocks.unlimited) {
        const t = App.clockTurn || App.state.turn;
        App.clocks[t] = Math.max(0, App.clocks[t] - 1);
        updateClockDisplay();
        if (t === App.state.user_color && App.clocks[t] > 0 && App.clocks[t] <= 20 && !App.lowTimeWarned) {
          App.lowTimeWarned = true;
          toast("⏱️ 剩余不到 20 秒，注意时间哦！", "warn", 2400);
          if (!App.busy && !App.currentAudio && !App.voiceRequest) {
            App.webActor?.react("surprised", { board: true, delay: 1400 });
          }
        }
        if (App.clocks[t] <= 0 && !App.busy && !App.timeoutInFlight) {
          handleClockTimeout(t);
          return;
        }
      }
      if (canAct() && moves().length > 0 && !App.busy && !App.currentAudio && !App.voiceRequest) {
        App.idleThinkSec = (App.idleThinkSec || 0) + 1;
        if (App.idleThinkSec >= 18) {
          App.idleThinkSec = -4;
          const sq = App.selectedSq || App.userArrows?.at(-1)?.to || App.state.check_square || App.hl?.to;
          App.webActor?.react("watch", { look: boardGaze(sq), board: true, delay: 2600 });
        }
      } else {
        App.idleThinkSec = 0;
      }
    }, 1000);
  }

  // ── Navigation through history ─────────────────────────────────────────
  function setViewPly(ply, opts = {}) {
    const max = moves().length;
    const target = Math.max(0, Math.min(max, ply));
    const prev = App.viewPly;
    if (target === prev) return;
    const step = Math.abs(target - prev) === 1 && !opts.instant;
    App.viewPly = target;

    const m = target > 0 ? moves()[target - 1] : null;
    if (step && m) {
      App.hl = { from: m.uci.slice(0, 2), to: m.uci.slice(2, 4) };
      renderPosition(fenAtPly(target), { animate: true, from: App.hl.from, to: App.hl.to });
      playMoveSoundSoon(m);
    } else {
      App.hl = m ? { from: m.uci.slice(0, 2), to: m.uci.slice(2, 4) } : null;
      renderPosition(fenAtPly(target), { animate: false });
    }
    App.selectedSq = null;
    updateBoardClasses();
    renderArrows();
    renderClsBadge();
    renderMoveInspector();
    renderEvalBar();
    renderMovesTable();
  }

  // ── Actions ────────────────────────────────────────────────────────────
  function switchSidebarTab(tabId) {
    if (!["play", "review", "archive"].includes(tabId)) return;
    App.activeTab = tabId;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabId}`);
    });
    if (tabId === "archive") refreshArchivePanel();
  }

  async function refreshArchivePanel() {
    const mBox = $("archiveMistakesList");
    const gBox = $("archiveMatchesList");
    const statEl = $("archiveSolvedStat");
    const filterBtn = $("btnToggleUnsolvedOnly");
    if (!mBox || !gBox) return;
    try {
      const { mistakes = [], matches = [] } = await apiGet("/api/archive");
      const solvedTotal = mistakes.filter((x) => x.solved).length;
      if (statEl) {
        statEl.textContent = mistakes.length ? `（已攻克 ${solvedTotal}/${mistakes.length}）` : "";
      }
      if (filterBtn) {
        filterBtn.classList.toggle("active", App.archiveOnlyUnsolved);
        filterBtn.textContent = App.archiveOnlyUnsolved ? "显示全部" : "只看待攻克";
      }
      const visibleMistakes = App.archiveOnlyUnsolved
        ? mistakes.filter((x) => !x.solved)
        : mistakes;

      mBox.innerHTML = "";
      if (!mistakes.length) {
        const empty = document.createElement("div");
        empty.className = "archive-empty";
        empty.textContent = "还没有收录错题。完成对局或点击「赛后深度复盘」后，你的失误与漏着会自动收入这里供随时重练。";
        mBox.appendChild(empty);
      } else if (!visibleMistakes.length) {
        const empty = document.createElement("div");
        empty.className = "archive-empty";
        empty.textContent = "🎉 当前收录的错题已全部攻克！点击右上角「显示全部」可随时温习。";
        mBox.appendChild(empty);
      } else {
        for (const item of visibleMistakes) {
          const row = document.createElement("div");
          row.className = `km-row${item.solved ? " is-solved" : ""}`;
          const left = document.createElement("div");
          left.className = "km-left";
          const pill = document.createElement("span");
          pill.className = "cls-pill";
          pill.style.background = item.color || "#e58f2a";
          pill.textContent = `${item.badge} ${item.label_zh}`;
          const solvedBadge = item.solved ? `<span class="solved-tag">✓ 已攻克</span>` : "";
          const revealBest = item.solved ? ` → 正解 ${escapeHtml(item.best_move_san)}` : "";
          const info = document.createElement("div");
          info.innerHTML = `<div><b>第 ${item.ply} 手 ${escapeHtml(item.san)}</b>${revealBest}${solvedBadge}</div>` +
            `<div class="archive-meta">vs ${escapeHtml(item.display_name)} · ${escapeHtml(item.opening_name || "")}</div>`;
          left.append(pill, info);

          const btns = document.createElement("div");
          btns.className = "km-btns";
          const bDrill = document.createElement("button");
          bDrill.className = item.solved ? "tiny-btn" : "tiny-btn warn";
          bDrill.textContent = item.solved ? "🔄 温习" : "🎯 重练";
          bDrill.onclick = () => startMistakeDrill(item.match_key, item.ply, bDrill);
          btns.appendChild(bDrill);
          row.append(left, btns);
          mBox.appendChild(row);
        }
      }

      gBox.innerHTML = "";
      if (!matches.length) {
        const empty = document.createElement("div");
        empty.className = "archive-empty";
        empty.textContent = "暂无已归档的历史对局。";
        gBox.appendChild(empty);
      } else {
        for (const g of matches) {
          const row = document.createElement("div");
          row.className = "km-row";
          const left = document.createElement("div");
          left.className = "km-left";
          const pill = document.createElement("span");
          pill.className = "cls-pill";
          const won = g.winner && g.winner === g.user_color;
          const draw = g.winner === "draw" || g.result === "1/2-1/2";
          pill.style.background = g.result === "*" ? "#5c6bc0" : won ? "#5b9f49" : draw ? "#78909c" : "#c75d5d";
          pill.textContent = g.result === "*" ? "复盘" : won ? "胜利" : draw ? "和棋" : "惜败";
          const accTxt = g.accuracy != null ? ` · 准确度 ${Number(g.accuracy).toFixed(1)}%` : "";
          const info = document.createElement("div");
          info.innerHTML = `<div><b>vs ${escapeHtml(g.display_name)}</b>（${g.plies} 手${accTxt}）</div>` +
            `<div class="archive-meta">${escapeHtml(g.opening_name || "")} · ${escapeHtml(g.played_at || "")}</div>`;
          left.append(pill, info);

          const btns = document.createElement("div");
          btns.className = "km-btns";
          const bLoad = document.createElement("button");
          bLoad.className = "tiny-btn";
          bLoad.textContent = "📂 载入";
          bLoad.onclick = () => loadArchivedMatch(g.match_key, bLoad);
          btns.appendChild(bLoad);
          row.append(left, btns);
          gBox.appendChild(row);
        }
      }
    } catch (err) {
      toast("读取错题与历史失败：" + err.message, "error");
    }
  }

  function renderDrillBanner() {
    const box = $("drillBanner");
    if (!box) return;
    const d = App.state?.drill;
    if (!d) {
      box.classList.add("hidden");
      box.classList.remove("is-solved");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.classList.toggle("is-solved", d.status === "solved");
    const rem = Number(d.remaining_unsolved || 0);
    const textEl = document.createElement("div");
    textEl.className = "drill-banner-text";
    const btns = document.createElement("div");
    btns.className = "drill-banner-btns";

    if (d.status === "solved") {
      textEl.textContent = `✅ 错题已攻克（走出 ${d.played_san || d.best_move_san}）${rem > 0 ? `· 还剩 ${rem} 道待攻克` : "· 错题已全部攻克！"}`;
      if (rem > 0) {
        const bNext = document.createElement("button");
        bNext.type = "button";
        bNext.className = "tiny-btn warn";
        bNext.textContent = "🎯 下一道错题";
        bNext.onclick = () => startNextMistakeDrill(bNext);
        btns.appendChild(bNext);
      }
    } else if (d.status === "missed") {
      textEl.textContent = `💡 刚才 ${d.played_san || "这一步"} 仍有破绽（上次失误：${d.original_san}）`;
      const bRetry = document.createElement("button");
      bRetry.type = "button";
      bRetry.className = "tiny-btn warn";
      bRetry.textContent = "↩️ 重试本题";
      bRetry.onclick = () => takeback(bRetry);
      btns.appendChild(bRetry);
      if (rem > 1) {
        const bSkip = document.createElement("button");
        bSkip.type = "button";
        bSkip.className = "tiny-btn";
        bSkip.textContent = "下一题 ›";
        bSkip.onclick = () => startNextMistakeDrill(bSkip);
        btns.appendChild(bSkip);
      }
    } else {
      textEl.textContent = `🎯 错题闯关 · 找出比上次 ${d.original_san}（${d.label_zh || "失误"}）更好的走法`;
      if (rem > 1) {
        const bSkip = document.createElement("button");
        bSkip.type = "button";
        bSkip.className = "tiny-btn";
        bSkip.textContent = "换一题 ›";
        bSkip.onclick = () => startNextMistakeDrill(bSkip);
        btns.appendChild(bSkip);
      }
    }
    box.replaceChildren(textEl, btns);
  }

  async function startNextMistakeDrill(btn) {
    if (!guardIdle()) return;
    await withButton(btn, "…", async () => {
      try {
        const leave = await confirmUnfinishedSwitch();
        if (!leave) return;
        interruptTurn();
        const cur = App.state?.drill || {};
        const res = await apiPost("/api/archive/drill_next", {
          exclude_match_key: cur.match_key || "",
          exclude_ply: typeof cur.ply === "number" ? cur.ply : -1,
          save_current: leave.saveCurrent,
        });
        if (res.done) {
          toast("🎉 所有收录的错题都已攻克啦！", "success");
          renderDrillBanner();
          return;
        }
        App.gameSeq++;
        $("gameOverBanner").classList.add("hidden");
        applyState(res.state, { autoFlip: true, resetClock: true, snapToEnd: true });
        switchSidebarTab("play");
        toast(`已切换至下一道错题（剩余 ${res.remaining_unsolved} 道待攻克）`, "success");
        if (res.state.has_pending_commentary) triggerAsyncCommentary();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function startMistakeDrill(matchKey, ply, btn) {
    if (!guardIdle()) return;
    await withButton(btn, "…", async () => {
      try {
        const leave = await confirmUnfinishedSwitch();
        if (!leave) return;
        interruptTurn();
        const res = await apiPost("/api/archive/drill", {
          match_key: matchKey, ply, save_current: leave.saveCurrent,
        });
        App.gameSeq++;
        $("gameOverBanner").classList.add("hidden");
        applyState(res.state, { autoFlip: true, resetClock: true, snapToEnd: true });
        switchSidebarTab("play");
        toast("已载入错题局面，找出更好的那一手吧！", "success");
        if (res.state.has_pending_commentary) triggerAsyncCommentary();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function loadArchivedMatch(matchKey, btn) {
    if (!guardIdle()) return;
    await withButton(btn, "…", async () => {
      try {
        const leave = await confirmUnfinishedSwitch();
        if (!leave) return;
        interruptTurn();
        const res = await apiPost("/api/archive/load", {
          match_key: matchKey, save_current: leave.saveCurrent,
        });
        App.gameSeq++;
        applyState(res.state, { autoFlip: true, resetClock: true, snapToEnd: true });
        switchSidebarTab("review");
        toast("已载入历史对局棋谱", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function assistantSubtitleMessages() {
    return (App.state?.chat_history || []).filter((m) => m.role === "assistant" && String(m.text || "").trim());
  }

  function moveSubtitle(delta) {
    const list = assistantSubtitleMessages();
    if (!list.length) return;
    const current = list.findIndex((m) => `${m.id ?? ""}:${m.text || ""}` === App.subtitleKey);
    const next = Math.max(0, Math.min(list.length - 1, (current < 0 ? list.length - 1 : current) + delta));
    if (next === current) return;
    App.subtitleKey = `${list[next].id ?? ""}:${list[next].text || ""}`;
    App.subtitleExpanded = false;
    renderCompanionStage();
  }

  async function replayCurrentSubtitle() {
    const msg = assistantSubtitleMessages().find((m) => `${m.id ?? ""}:${m.text || ""}` === App.subtitleKey);
    const speech = speechTextFor(msg);
    if (!speech) {
      toast("这段字幕没有可复读的语音", "info");
      return;
    }
    if (!App.voice.available) {
      toast("请在声音设置中检查语音引擎", "warn", 4200);
      return;
    }
    const button = $("btnReplaySubtitle");
    await withButton(button, "…", async () => {
      try {
        await playGirlVoiceDirect(speech, App.state?.character || "", linePerformance(msg));
      } catch (err) {
        toast("复读失败：" + err.message, "error");
      }
    });
  }

  function toggleSidebar() {
    document.body.classList.toggle("sidebar-collapsed");
    App.sidebarCollapsed = document.body.classList.contains("sidebar-collapsed");
    const button = $("btnCollapseSidebar");
    button.setAttribute("aria-label", App.sidebarCollapsed ? "展开侧栏" : "折叠侧栏");
    button.setAttribute("aria-expanded", String(!App.sidebarCollapsed));
    button.title = App.sidebarCollapsed ? "展开侧栏" : "折叠侧栏";
    button.textContent = App.sidebarCollapsed ? "▶" : "◀";
    requestAnimationFrame(fitBoard);
  }

  function guardIdle() {
    if (App.busy) {
      toast("这一步还没走完，稍等一下", "info", 1800);
      return false;
    }
    return true;
  }

  async function runGameReview() {
    switchSidebarTab("review");
    const b1 = $("btnRunReview");
    const b2 = $("btnRunReviewFromTab");
    b1.classList.add("review-cta");
    await withButton(b1, "⏳ 正在逐手复盘…", async () =>
      withButton(b2, "⏳ 正在生成报告…", async () => {
        const seq = App.gameSeq;
        const pollTimer = setInterval(async () => {
          try {
            const { progress } = await apiGet("/api/game/review_status");
            if (!progress?.active || seq !== App.gameSeq || !progress.total) return;
            const pct = Math.min(99, Math.round((progress.done / progress.total) * 100));
            const label = `⏳ 深度复盘 ${progress.done}/${progress.total} (${pct}%)…`;
            if (b1?.disabled) b1.textContent = label;
            if (b2?.disabled) b2.textContent = label;
          } catch (_) {}
        }, 320);
        try {
          const res = await apiPost("/api/game/review");
          if (seq !== App.gameSeq) return;
          applyState(res.state);
          renderReviewPanel(res.review);
          toast("复盘报告已生成，点曲线或关键转折可以回看", "success");
        } catch (err) {
          if (seq === App.gameSeq) toast("复盘失败：" + err.message, "error");
        } finally {
          clearInterval(pollTimer);
        }
      })
    );
  }

  async function askGirlCoachMove(ply, btn) {
    await withButton(btn, "…", async () => {
      const dots = $("thinkingDots");
      dots.classList.remove("hidden");
      try {
        const res = await apiPost("/api/game/coach_move", { ply });
        if (res.message && App.state) {
          App.state.chat_history.push(res.message);
          if (res.relationship) App.state.relationship = res.relationship;
          renderCompanionStage();
        }
      } catch (err) {
        toast(err.message, "error");
      } finally {
        dots.classList.add("hidden");
      }
    });
  }

  async function retryFromPly(ply, btn) {
    await withButton(btn, "…", async () => {
      try {
        interruptTurn();
        const res = await apiPost("/api/game/retry_ply", { ply });
        App.gameSeq++;
        applyState(res.state, { snapToEnd: true });
        switchSidebarTab("play");
        toast(`已回到第 ${Math.max(0, ply - 1)} 手，重新走这一步吧`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function requestHint(btn) {
    if (!guardIdle()) return;
    await withButton(btn, "💡 思考中…", async () => {
      try {
        const res = await apiPost("/api/game/hint");
        if (res.best_move_uci && res.best_move_uci.length >= 4) {
          App.hintArrow = { from: res.best_move_uci.slice(0, 2), to: res.best_move_uci.slice(2, 4) };
          renderArrows();
          flashSquare(App.hintArrow.from);
          flashSquare(App.hintArrow.to);
        }
        if (res.message && App.state) {
          App.state.chat_history.push(res.message);
          renderCompanionStage();
        }
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function takeback(btn) {
    if (!guardIdle()) return;
    await withButton(btn, "↩️ 悔棋中…", async () => {
      try {
        interruptTurn();
        const res = await apiPost("/api/game/takeback");
        App.gameSeq++;
        applyState(res.state, { snapToEnd: true });
        toast("已悔棋一步", "success", 2200);
        if (res.state.has_pending_commentary) triggerAsyncCommentary();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function offerDraw(btn) {
    if (!guardIdle()) return;
    await withButton(btn, "🤝 询问中…", async () => {
      try {
        interruptTurn();
        const res = await apiPost("/api/game/offer_draw");
        applyState(res.state, { mergeChat: true });
        if (res.state.outcome?.over) toast("她接受了和棋", "success");
        if (res.state.has_pending_commentary) triggerAsyncCommentary();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function resign(btn) {
    if (!guardIdle()) return;
    const ok = await confirmDialog("投子认输", "确定要向她认输吗？这盘棋会就此结束。", "认输");
    if (!ok) return;
    await withButton(btn, "🏳️ 认输中…", async () => {
      try {
        interruptTurn();
        const res = await apiPost("/api/game/resign");
        applyState(res.state, { mergeChat: true });
        refreshCharactersCatalog();
        if (res.state.has_pending_commentary) triggerAsyncCommentary();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  // ── Character picker ───────────────────────────────────────────────────
  async function refreshCharactersCatalog() {
    try {
      const data = await apiGet("/api/characters");
      App.catalogBands = data.bands || [];
      App.catalogChars = data.characters || [];
      return true;
    } catch (_) {
      return false;
    }
  }

  async function openNewGameModal() {
    try {
      App.pickerChar = App.state?.character || "";
      $("setupRandomCostume").checked = !!App.state?.random_costume;
      if ($("setupOpeningCoach")) $("setupOpeningCoach").checked = !!App.state?.opening_coach;
      if (!App.catalogChars.length) {
        const data = await apiGet("/api/characters");
        App.catalogBands = data.bands || [];
        App.catalogChars = data.characters || [];
      } else {
        refreshCharactersCatalog().then((ok) => {
          if (ok && !$("newGameModal").classList.contains("hidden")) {
            renderCharGrid();
          }
        });
      }
      renderBandFilters();
      renderCharGrid();
      renderSelectedPersonaDetail({ syncWardrobe: false });
      $("newGameModal").classList.remove("hidden");
    } catch (err) {
      toast("角色列表加载失败：" + err.message, "error");
    }
  }

  function renderBandFilters() {
    const bar = $("bandFilterBar");
    bar.innerHTML = "";
    const mk = (id, label) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `band-chip ${App.selectedBandFilter === id ? "active" : ""}`;
      chip.textContent = label;
      chip.onclick = () => {
        App.selectedBandFilter = id;
        renderBandFilters();
        renderCharGrid();
      };
      bar.appendChild(chip);
    };
    mk("all", `全部（${App.catalogChars.length}）`);
    for (const b of App.catalogBands) mk(b.id, b.display);
  }

  function renderCharGrid() {
    const grid = $("charPickerGrid");
    grid.innerHTML = "";
    const list = App.catalogChars.filter(
      (c) => App.selectedBandFilter === "all" || c.band_id === App.selectedBandFilter
    );
    for (const c of list) {
      const card = document.createElement("div");
      card.className = `char-card ${App.pickerChar === c.character ? "selected" : ""}`;
      const rec = c.record || {};
      const recHtml = rec.games > 0
        ? `<div class="char-record-line">⚔️ ${rec.wins}胜${rec.draws}和${rec.losses}负 · 💖${rec.affection ?? 50}</div>`
        : (rec.affection && rec.affection !== 50
            ? `<div class="char-record-line">💖 好感 ${rec.affection}（${escapeHtml(rec.affection_label || "普通")}）</div>`
            : "");
      card.innerHTML = `
        <img src="/api/avatar/${c.character}" alt="${escapeHtml(c.display_name)}" loading="lazy" />
        <div class="char-card-info">
          <div class="char-card-name">${escapeHtml(c.display_name)}</div>
          <div class="char-card-elo">♟ ${c.elo}</div>
          <div class="char-tags">${c.costumes.length ? `${c.costumes.length} 套服装` : "示例立绘"}</div>
          ${recHtml}
        </div>
      `;
      card.onclick = () => {
        if (App.pickerChar === c.character) return;
        App.pickerChar = c.character;
        renderCharGrid();
        renderSelectedPersonaDetail({ syncWardrobe: true });
      };
      grid.appendChild(card);
    }
  }

  function renderSelectedPersonaDetail({ syncWardrobe = false } = {}) {
    const c = App.catalogChars.find((x) => x.character === App.pickerChar) || App.catalogChars[0];
    if (!c) return;
    const outfits = c.costumes || [];
    const random = $("setupRandomCostume");
    random.disabled = outfits.length < 2;
    const savedWardrobe = c.record?.wardrobe || null;
    if (syncWardrobe) {
      if (c.character === App.state?.character) {
        random.checked = !random.disabled && !!App.state.random_costume;
      } else if (savedWardrobe) {
        random.checked = !random.disabled && !!savedWardrobe.random_costume;
      } else {
        random.checked = false;
      }
    }
    if (random.disabled) random.checked = false;
    $("costumeRow").classList.remove("hidden");
    $("costumeCount").textContent = outfits.length ? `· ${outfits.length} 套` : "";
    const picker = $("setupCostume");
    picker.replaceChildren(...outfits.map(({id, name}, i) => new Option(i ? name : `默认 · ${name}`, id)));
    if (!outfits.length) picker.add(new Option("小凛 · 示例立绘", ""));
    if (c.character === App.state?.character && App.state.costume) {
      picker.value = App.state.costume;
    } else if (savedWardrobe?.costume && outfits.some((o) => o.id === savedWardrobe.costume)) {
      picker.value = savedWardrobe.costume;
    }
    App.webActor?.menu(c.character);
    picker.disabled = random.checked;

    const sigW = (c.signature_openings_white || []).map((o) => `${o.eco} ${o.name_zh}`).join(" / ");
    const sigB = (c.signature_openings_black || []).map((o) => `${o.eco} ${o.name_zh}`).join(" / ");
    const sigText = [sigW ? `执白 ${sigW}` : "", sigB ? `执黑 ${sigB}` : ""].filter(Boolean).join(" · ");
    const rec = c.record || {};
    const accPart = rec.best_accuracy != null ? ` · 最高准确度 <b>${rec.best_accuracy}%</b>` : "";
    const favPart = rec.favorite_opening ? ` · 常下 <b>${escapeHtml(rec.favorite_opening)}</b>` : "";
    const recordSummary = rec.games > 0
      ? `<span>🏆 交手 <b>${rec.games}</b> 局（<b>${rec.wins}</b>胜 <b>${rec.draws}</b>和 <b>${rec.losses}</b>负）${accPart}${favPart}</span>`
      : `<span>🏆 交手记录 <b>尚未完赛</b></span>`;
    const relSummary = `<span>💖 好感 <b>${rec.affection ?? 50}</b>（${escapeHtml(rec.affection_label || "普通")}）</span>`;

    $("selectedPersonaDetail").innerHTML = `
      <div class="persona-head">
        <span class="persona-name">${escapeHtml(c.display_name)}</span>
        <span class="elo-badge">${c.elo}</span>
        <span class="style-chip">${escapeHtml(c.style_title)}</span>
      </div>
      <div class="persona-summary">${escapeHtml(c.style_summary)}</div>
      <div class="trait-bars">
        <span>⚔️ 进攻欲望 <b>${Math.round(c.aggression * 100)}%</b></span>
        <span>🎲 弃子冒险 <b>${Math.round(c.risk_appetite * 100)}%</b></span>
        <span>🏰 局面控制 <b>${Math.round(c.positional_weight * 100)}%</b></span>
      </div>
      <div class="persona-extra-meta">
        ${sigText ? `<span>📖 拿手开局 <b>${escapeHtml(sigText)}</b></span>` : ""}
        ${recordSummary}
        ${relSummary}
      </div>
    `;
  }

  async function startNewGame(body) {
    const leave = await confirmUnfinishedSwitch();
    if (!leave) return false;
    const localModel = body.costume?.startsWith("local:") ? body.costume : "";
    if (localModel) body.costume = "";
    interruptTurn();
    const res = await apiPost("/api/game/new", { ...body, save_current: leave.saveCurrent });
    const catEntry = App.catalogChars.find((x) => x.character === res.state.character);
    if (catEntry && !localModel) {
      catEntry.record = catEntry.record || {};
      catEntry.record.wardrobe = {
        costume: res.state.random_costume ? "" : (res.state.costume || ""),
        random_costume: !!res.state.random_costume,
      };
    }
    App.webActor?.commit(res.state.character, localModel);
    galCancelTypewrite();
    galResetSubtitle();
    App.subtitleKey = "";
    App.subtitleExpanded = false;
    App.lastPresentedKey = "";
    App.renderedSubtitleKey = "";
    App.gameSeq++;
    App.selectedSq = null;
    App.hintArrow = null;
    App.userArrows = [];
    App.markedSquares.clear();
    App.busy = false;
    $("gameOverBanner").classList.add("hidden");
    const list = res.state.moves || [];
    const aiOpened = list.length > 0 && list[list.length - 1].mover === res.state.ai_color;
    // Show the position before her opening move, then let it travel.
    applyState(res.state, {
      autoFlip: true,
      resetClock: true,
      viewPly: aiOpened ? list.length - 1 : list.length,
    });
    App.webActor?.react("wave", {board:true});
    prewarmVoice();
    if (res.state.has_pending_commentary) triggerAsyncCommentary();
    if (aiOpened) await animateOpeningMoveIfAny();
    return true;
  }

  // ── LLM settings ───────────────────────────────────────────────────────
  async function refreshLlmStatusBadge() {
    try {
      const { settings } = await apiGet("/api/llm/settings");
      const btn = $("btnOpenLlmModal");
      const txt = $("llmStatusText");
      if (settings.voice) applyVoiceSettings(settings.voice);
      btn.classList.toggle("llm-ready", !!settings.configured);
      txt.textContent = settings.configured ? "AI 已就绪" : "AI 配置";
      return settings;
    } catch (_) {
      return null;
    }
  }

  // ── Voice & sound settings ─────────────────────────────────────────────
  function applyVoiceSettings(v) {
    if (App.voice.provider && App.voice.provider !== v.provider) stopCurrentAudio();
    App.voice = {
      provider: v.provider || 'cloud', model: v.model,
      installed: v.local_installed,
      enabled: !!v.enabled,
      volume: Number(v.volume ?? 0.9),
      speed: Number(v.speed ?? 1.0),
      language: v.language === "Chinese" ? "Chinese" : "Japanese",
      sfx_volume: Number(v.sfx_volume ?? 0.8),
      available: !!v.available,
      llm_disable_thinking: v.llm_disable_thinking !== false,
    };
    if (App.voice.sfx_volume > 0) App.lastSfxVolume = App.voice.sfx_volume;
    SoundFX.volume = App.voice.sfx_volume;
    if (App.currentAudio) App.currentAudio.volume = App.voice.volume;
    renderVoiceControls();
  }

  function renderVoiceControls() {
    const v = App.voice;
    const on = v.enabled && v.available;
    const voiceBtn = $("btnOpenVoiceModal");
    if (voiceBtn) voiceBtn.classList.toggle("active", on);
    const voiceTxt = $("voiceBtnText");
    if (voiceTxt) voiceTxt.textContent = on ? "声音 · 语音开" : "声音";
    const quick = $("btnVoiceQuick");
    if (quick) {
      quick.classList.toggle("active", on);
      quick.textContent = on ? "🔊 语音开" : "🔇 语音关";
    }
    const set = (id, value) => {
      const el = $(id);
      if (el) el.value = value;
    };
    const chk = (id, value) => {
      const el = $(id);
      if (el) el.checked = !!value;
    };
    const txt = (id, value) => {
      const el = $(id);
      if (el) el.textContent = value;
    };
    chk("chkVoiceEnabled", v.enabled);
    set('selVoiceProvider', v.provider || 'cloud');
    set("selVoiceLanguage", v.language);
    set("rngVoiceVolume", Math.round(v.volume * 100));
    set("rngVoiceSpeed", v.speed);
    set("rngSfxVolume", Math.round(v.sfx_volume * 100));
    chk("chkLlmFast", v.llm_disable_thinking);
    txt("lblVoiceVolume", `${Math.round(v.volume * 100)}%`);
    txt("lblVoiceSpeed", `${v.speed.toFixed(2)}×`);
    txt("lblSfxVolume", v.sfx_volume > 0 ? `${Math.round(v.sfx_volume * 100)}%` : "静音");
    const hint = $("voiceKeyHint");
    if (hint) {
      hint.textContent = v.provider === 'local'
        ? !v.installed ? '本地模型或运行环境尚未安装。' : '启动时自动预加载本地模型到显卡，就绪后即可离线配音。'
        : v.available
        ? `语音由硅基流动 ${v.model || "CosyVoice2"} 克隆当前少女的声优生成。`
        : "还没有填写硅基流动 API Key，所以角色语音不可用；落子音效不受影响。在「AI 配置」里填 Key 后即可试听。";
    }
    const sampleBtn = $("btnVoiceSample");
    if (sampleBtn) sampleBtn.disabled = !v.available;
  }

  function openVoiceModal() {
    renderVoiceControls();
    $("voiceSampleText").textContent = "";
    $("voiceModal").classList.remove("hidden");
  }

  async function saveVoiceSettings(btn) {
    const body = {
      provider: $('selVoiceProvider').value,
      enabled: $("chkVoiceEnabled").checked,
      language: $("selVoiceLanguage").value,
      volume: Number($("rngVoiceVolume").value) / 100,
      speed: Number($("rngVoiceSpeed").value),
      sfx_volume: Number($("rngSfxVolume").value) / 100,
      llm_disable_thinking: $("chkLlmFast").checked,
    };
    await withButton(btn, "保存中…", async () => {
      try {
        const res = await apiPost("/api/voice/settings", body);
        applyVoiceSettings(res.voice);
        toast("声音设置已保存", "success", 2200);
      } catch (err) {
        toast("保存失败：" + err.message, "error");
      }
    });
  }

  async function playVoiceSample(btn) {
    if (!App.voice.available) {
      toast("请检查语音引擎设置", "warn");
      return;
    }
    const lang = $("selVoiceLanguage").value;
    const character = App.state?.character || "";
    await withButton(btn, "⏳ 正在合成…", async () => {
      const label = $("voiceSampleText");
      label.textContent = "";
      try {
        await requestVoice("/api/voice/sample", { character, language: lang },
          { onSample: (text) => { label.textContent = text; } });
      } catch (err) {
        toast("试听失败：" + err.message, "error");
      }
    });
  }

  async function toggleVoiceQuick() {
    if (!App.voice.available) {
      openVoiceModal();
      toast("请检查语音引擎设置", "warn");
      return;
    }
    const next = !App.voice.enabled;
    try {
      const res = await apiPost("/api/voice/settings", { enabled: next });
      applyVoiceSettings(res.voice);
      if (next) prewarmVoice();
      else stopCurrentAudio();
      toast(next ? "角色语音已开启" : "角色语音已关闭", "info", 2000);
    } catch (err) {
      toast("切换失败：" + err.message, "error");
    }
  }

  function prewarmVoice() {
    if (App.voice.provider === 'local') return;
    if (!App.voice.enabled || !App.voice.available || !App.state?.character) return;
    apiPost("/api/voice/prewarm", { character: App.state.character }).catch(() => {});
  }

  async function openLlmModal() {
    const settings = await refreshLlmStatusBadge();
    if (settings) {
      $("inpLlmUrl").value = settings.llm_api_url || "";
      $("inpLlmKey").value = "";
      $("savedKeyHint").textContent = settings.llm_api_key_masked
        ? `（已保存 ${settings.llm_api_key_masked}）`
        : "（未配置，将使用内置台词库）";
      $("inpLlmModel").value = settings.llm_model_id || "";
      $("inpLlmMode").value = settings.llm_api_mode || "chat_completions";
      $("inpUserName").value = settings.user_name || "";
      $("inpSfTtsKey").value = "";
      $("savedSfKeyHint").textContent = settings.siliconflow_tts_key_masked
        ? `（已保存 ${settings.siliconflow_tts_key_masked}）`
        : "（未保存）";
      $("inpSfTtsModel").value = settings.siliconflow_tts_model || "FunAudioLLM/CosyVoice2-0.5B";

      const chips = $("llmPresetChips");
      chips.innerHTML = "";
      for (const p of settings.presets || []) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip-btn";
        b.textContent = `⚡ ${p.label}`;
        b.onclick = () => {
          $("inpLlmUrl").value = p.api_url;
          $("inpLlmModel").value = p.model_id;
          $("inpLlmMode").value = p.api_mode;
        };
        chips.appendChild(b);
      }
    }
    $("llmModal").classList.remove("hidden");
  }

  async function sendChatToGirl(text) {
    if (!text) return;
    const seq = App.gameSeq;
    const dots = $("thinkingDots");
    dots.classList.remove("hidden");
    const btn = $("btnSendChat");
    btn.disabled = true;
    try {
      const res = await apiPost("/api/game/chat", { text });
      if (seq !== App.gameSeq || !App.state) return;
      const delta = Array.isArray(res.recent_chat) && res.recent_chat.length
        ? res.recent_chat
        : (res.message ? [res.message] : []);
      if (delta.length) {
        App.state.chat_history = mergeChatHistory(App.state.chat_history, delta);
      }
      if (res.relationship) App.state.relationship = res.relationship;
      renderPlayerBars();
      renderCompanionStage();
    } catch (err) {
      if (seq === App.gameSeq) toast(err.message, "error");
    } finally {
      if (seq === App.gameSeq) dots.classList.add("hidden");
      btn.disabled = false;
    }
  }

  // ── Event wiring ───────────────────────────────────────────────────────
  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.addEventListener("click", () => {
        if (document.body.classList.contains("sidebar-collapsed")) toggleSidebar();
        switchSidebarTab(b.dataset.tab);
      });
    });
    $("btnCollapseSidebar").onclick = toggleSidebar;
    const btnUnsolved = $("btnToggleUnsolvedOnly");
    if (btnUnsolved) {
      btnUnsolved.onclick = () => {
        App.archiveOnlyUnsolved = !App.archiveOnlyUnsolved;
        refreshArchivePanel();
      };
    }
    $("btnSubtitlePrev").onclick = () => moveSubtitle(-1);
    $("btnSubtitleNext").onclick = () => moveSubtitle(1);
    $("btnReplaySubtitle").onclick = replayCurrentSubtitle;
    $("btnToggleJapanese").onclick = () => {
      if (!$("btnToggleJapanese").disabled) App.subtitleExpanded = !App.subtitleExpanded;
      renderCompanionStage();
    };
    $("latestSpeechBubble").addEventListener("wheel", (ev) => {
      const distance = ev.deltaX;
      if (Math.abs(distance) < 18) return;
      ev.preventDefault();
      moveSubtitle(distance > 0 ? 1 : -1);
    }, { passive: false });
    $("latestSpeechBubble").addEventListener("pointerdown", (ev) => {
      if (ev.target.closest("button")) return;
      App.subtitlePointer = { x: ev.clientX, y: ev.clientY };
      ev.currentTarget.setPointerCapture(ev.pointerId);
    });
    $("latestSpeechBubble").addEventListener("pointerup", (ev) => {
      if (!App.subtitlePointer) return;
      const dx = ev.clientX - App.subtitlePointer.x;
      const dy = ev.clientY - App.subtitlePointer.y;
      App.subtitlePointer = null;
      if (ev.currentTarget.hasPointerCapture(ev.pointerId)) ev.currentTarget.releasePointerCapture(ev.pointerId);
      if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.25) moveSubtitle(dx < 0 ? 1 : -1);
    });
    $("latestSpeechBubble").addEventListener("pointercancel", () => { App.subtitlePointer = null; });

    document.querySelectorAll("[data-close]").forEach((b) => {
      b.addEventListener("click", () => $(b.dataset.close).classList.add("hidden"));
    });

    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (ev) => {
        if (ev.target === bd && bd.id !== "confirmModal") bd.classList.add("hidden");
      });
    });

    const boardOuter = $("boardOuter");
    boardOuter.addEventListener("pointerdown", onBoardPointerDown);
    boardOuter.addEventListener("pointermove", onBoardPointerMove);
    boardOuter.addEventListener("pointerup", onBoardPointerUp);
    boardOuter.addEventListener("pointercancel", onBoardPointerCancel);
    boardOuter.addEventListener("contextmenu", (ev) => ev.preventDefault());
    boardOuter.addEventListener("dragstart", (ev) => ev.preventDefault());

    $("btnCancelPromo").onclick = () => {
      closePromotionModal();
      clearSelection();
    };
    $("promoPopover").addEventListener("click", (ev) => {
      if (ev.target === $("promoPopover")) {
        closePromotionModal();
        clearSelection();
      }
    });

    $("btnToggleEval").onclick = (e) => {
      App.showEvalBar = !App.showEvalBar;
      e.currentTarget.classList.toggle("active", App.showEvalBar);
      renderEvalBar();
    };

    // ── Voice & sound controls ──
    $("btnOpenVoiceModal").onclick = openVoiceModal;
    $("btnVoiceQuick").onclick = toggleVoiceQuick;
    $("btnSaveVoiceSettings").onclick = (e) => saveVoiceSettings(e.currentTarget);
    $("btnVoiceSample").onclick = (e) => playVoiceSample(e.currentTarget);
    $("rngVoiceVolume").oninput = (e) => {
      App.voice.volume = Number(e.target.value) / 100;
      if (App.currentAudio) App.currentAudio.volume = App.voice.volume;
      $("lblVoiceVolume").textContent = `${e.target.value}%`;
    };
    $("rngVoiceSpeed").oninput = (e) => {
      App.voice.speed = Number(e.target.value);
      $("lblVoiceSpeed").textContent = `${App.voice.speed.toFixed(2)}×`;
    };
    $("rngSfxVolume").oninput = (e) => {
      App.voice.sfx_volume = Number(e.target.value) / 100;
      SoundFX.volume = App.voice.sfx_volume;
      $("lblSfxVolume").textContent = App.voice.sfx_volume > 0 ? `${e.target.value}%` : "静音";
      if (App.voice.sfx_volume > 0) SoundFX.play("select");
    };
    $('selVoiceProvider').onchange = e => {
      if (e.target.value === App.voice.provider) return renderVoiceControls();
      $('voiceKeyHint').textContent = '保存设置后切换语音引擎。';
      $('btnVoiceSample').disabled = true;
    };
    $("chkVoiceEnabled").onchange = (e) => {
      App.voice.enabled = e.target.checked;
      if (!App.voice.enabled) stopCurrentAudio();
    };
    $("selVoiceLanguage").onchange = (e) => {
      App.voice.language = e.target.value === "Chinese" ? "Chinese" : "Japanese";
      stopCurrentAudio();
    };
    $("chkLlmFast").onchange = (e) => {
      App.voice.llm_disable_thinking = e.target.checked;
    };

    $("selBoardTheme").onchange = (e) => {
      document.body.dataset.boardTheme = e.target.value;
    };

    const flipBoard = () => {
      App.flipped = !App.flipped;
      App.selectedSq = null;
      layoutSquares();
      repositionAllPieces();
      renderPlayerBars();
      renderEvalBar();
      updateBoardClasses();
      renderArrows();
      renderClsBadge();
    };
    $("btnFlipBoard").onclick = flipBoard;

    $("btnNavStart").onclick = () => setViewPly(0);
    $("btnNavPrev").onclick = () => setViewPly(App.viewPly - 1);
    $("btnNavNext").onclick = () => setViewPly(App.viewPly + 1);
    $("btnNavEnd").onclick = () => setViewPly(moves().length);

    window.addEventListener("keydown", (ev) => {
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (ev.key === "Escape") {
        if (!$("confirmModal").classList.contains("hidden")) {
          App.confirmCancel?.();
          return;
        }
        if (!$("promoPopover").classList.contains("hidden")) {
          closePromotionModal();
          clearSelection();
          return;
        }
        document.querySelectorAll(".modal-backdrop").forEach((bd) => bd.classList.add("hidden"));
        return;
      }
      if (document.querySelector(".modal-backdrop:not(.hidden)")) return;
      if (ev.key === "ArrowLeft") setViewPly(App.viewPly - 1);
      else if (ev.key === "ArrowRight") setViewPly(App.viewPly + 1);
      else if (ev.key === "Home") setViewPly(0);
      else if (ev.key === "End") setViewPly(moves().length);
      else if (ev.key === "f" || ev.key === "F") flipBoard();
    });

    $("btnCoachThisMove").onclick = (e) => {
      const m = currentViewedMove();
      if (m) askGirlCoachMove(m.ply, e.currentTarget);
    };
    $("btnRetryThisMove").onclick = (e) => {
      const m = currentViewedMove();
      if (m) retryFromPly(m.ply, e.currentTarget);
    };

    $("btnRunReview").onclick = runGameReview;
    $("btnRunReviewFromTab").onclick = runGameReview;
    $("btnBannerReview").onclick = () => {
      $("gameOverBanner").classList.add("hidden");
      runGameReview();
    };
    $("btnCloseBanner").onclick = () => $("gameOverBanner").classList.add("hidden");
    $("btnBannerRematch").onclick = () => {
      $("gameOverBanner").classList.add("hidden");
      startNewMatchFromCurrent();
    };

    $("btnHint").onclick = (e) => requestHint(e.currentTarget);
    $("btnTakeback").onclick = (e) => takeback(e.currentTarget);
    $("btnOfferDraw").onclick = (e) => offerDraw(e.currentTarget);
    $("btnResign").onclick = (e) => resign(e.currentTarget);

    $("chatForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const inp = $("chatInput");
      const text = inp.value.trim();
      if (!text) return;
      inp.value = "";
      await sendChatToGirl(text);
    };

    document.querySelectorAll(".cast-panel > .chat-quick-chips .chip-btn").forEach((b) => {
      b.onclick = () => sendChatToGirl(b.dataset.msg);
    });

    const actorCanvas = $("webActor");
    if (actorCanvas) {
      actorCanvas.addEventListener("click", () => {
        if (!App.state || App.busy || App.currentAudio || App.voiceRequest) return;
        const stageEl = $("webStage");
        if (!stageEl || stageEl.dataset.state !== "ready" || stageEl.dataset.speaking === "true") return;
        const now = performance.now();
        if (now - (App.lastActorTapAt || 0) < 1600) return;
        App.lastActorTapAt = now;
        const moodLabel = App.state.table_mood?.label || "";
        const moodRest = App.state.table_mood?.rest || "";
        const pool = ["自信", "从容", "欣喜", "振奋"].includes(moodLabel)
          ? ["wink", "kime", "smile"]
          : moodRest === "serious"
          ? ["serious", "thinking", "nod"]
          : moodRest === "sad"
          ? ["shy", "sad", "smile"]
          : ["smile", "wink", "wave", "nod"];
        const tag = pool[App.actorTapStep++ % pool.length];
        App.webActor?.react(tag, { delay: 1850 });
      });
    }

    $("btnOpenNewGameModal").onclick = openNewGameModal;
    $("setupRandomCostume").onchange = (e) => {
      $("setupCostume").disabled = e.target.checked;
    };
    $("btnSwitchGirlQuick").onclick = openNewGameModal;

    $("btnConfirmStartGame").onclick = (e) => {
      const btn = e.currentTarget;
      const eloVal = $("setupEloMode").value;
      const body = {
        character: App.pickerChar,
        costume: $("setupCostume").disabled ? "" : $("setupCostume").value,
        random_costume: !!$("setupCostume").options.length && $("setupRandomCostume").checked,
        user_color: $("setupUserColor").value,
        custom_elo: eloVal === "persona" ? null : parseInt(eloVal, 10),
        time_control: $("setupTimeControl").value,
        commentary_mode: $("setupCommentaryMode").value,
        opening_coach: !!$("setupOpeningCoach")?.checked,
      };
      $("newGameModal").classList.add("hidden");
      withButton(btn, null, async () => {
        try {
          const started = await startNewGame(body);
          if (!started) {
            $("newGameModal").classList.remove("hidden");
            return;
          }
          const outfit = App.webActor?.localName(App.state.character) || App.state.costume_name;
          toast(outfit ? `新对局开始 · ${outfit}` : "新对局开始", "success", 2200);
        } catch (err) {
          toast("开局失败：" + err.message, "error");
        }
      });
    };

    $("btnOpenLlmModal").onclick = openLlmModal;
    $("btnSaveLlmSettings").onclick = (e) => {
      const btn = e.currentTarget;
      const sfKey = $("inpSfTtsKey").value.trim();
      const body = {
        llm_api_url: $("inpLlmUrl").value.trim(),
        llm_api_key: $("inpLlmKey").value.trim(),
        llm_model_id: $("inpLlmModel").value.trim(),
        llm_api_mode: $("inpLlmMode").value,
        user_name: $("inpUserName").value.trim(),
        siliconflow_tts_api_key: sfKey,
        siliconflow_tts_model: $("inpSfTtsModel").value,
      };
      withButton(btn, "保存中…", async () => {
        try {
          const res = await apiPost("/api/llm/settings", body);
          if (res.settings?.voice) applyVoiceSettings(res.settings.voice);
          $("llmModal").classList.add("hidden");
          toast("设置已保存并生效", "success");
          if (App.voice.enabled && App.voice.available) prewarmVoice();
        } catch (err) {
          toast("保存失败：" + err.message, "error");
        }
      });
    };

    $("btnOpenPgnModal").onclick = () => {
      $("txtCurrentFen").value = App.state?.fen || "";
      $("txtPgnArea").value = App.state?.pgn || "";
      $("pgnModal").classList.remove("hidden");
    };

    $("btnCopyPgn").onclick = async () => {
      try {
        await navigator.clipboard.writeText($("txtPgnArea").value);
        toast("PGN 已复制到剪贴板", "success", 2200);
      } catch (_) {
        $("txtPgnArea").select();
        toast("已选中棋谱，按 Ctrl+C 复制", "info");
      }
    };

    const btnDownloadPgn = $("btnDownloadPgn");
    if (btnDownloadPgn) {
      btnDownloadPgn.onclick = () => {
        const content = ($("txtPgnArea").value || App.state?.pgn || "").trim();
        if (!content) {
          toast("当前没有可导出的 PGN 棋谱", "warn");
          return;
        }
        const day = new Date().toISOString().slice(0, 10).replace(/-/g, "");
        const girl = (App.state?.character || "match").replace(/[^a-z0-9_]/gi, "");
        const eco = (App.state?.opening?.eco || "A00").replace(/[^A-Z0-9]/gi, "") || "PGN";
        const blob = new Blob([content + "\n"], { type: "application/x-chess-pgn;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `BandoriChess_${day}_${girl}_${eco}.pgn`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast("已下载 PGN 棋谱文件", "success", 2200);
      };
    }

    $("btnImportPgn").onclick = (e) => {
      const btn = e.currentTarget;
      withButton(btn, "导入中…", async () => {
        try {
          const text = $("txtPgnArea").value.trim();
          const leave = await confirmUnfinishedSwitch();
          if (!leave) return;
          interruptTurn();
          const res = await apiPost("/api/game/import_pgn", {
            pgn: text, save_current: leave.saveCurrent,
          });
          $("pgnModal").classList.add("hidden");
          App.gameSeq++;
          applyState(res.state, { snapToEnd: true });
          if (res.state.review) switchSidebarTab("review");
          toast("已导入棋谱", "success");
        } catch (err) {
          toast("导入失败：" + err.message, "error");
        }
      });
    };

  }

  async function startNewMatchFromCurrent() {
    if (!App.state) return;
    const nextColor = App.state.user_color === "white" ? "black" : "white";
    try {
      const started = await startNewGame({
        character: App.state.character,
        costume: App.webActor?.localId(App.state.character) || App.state.costume,
        random_costume: App.state.random_costume,
        user_color: nextColor,
        custom_elo: App.state.custom_elo,
        time_control: App.state.time_control,
        commentary_mode: App.state.commentary_mode,
        opening_coach: !!App.state.opening_coach,
      });
      if (!started) $("gameOverBanner").classList.remove("hidden");
    } catch (err) {
      toast("开局失败：" + err.message, "error");
    }
  }

  // ── Bootstrap ──────────────────────────────────────────────────────────
  async function init() {
    buildBoardOnce();
    bindEvents();
    startClockLoop();
    fitBoard();
    // Keep the board square when the window (or the panel widths) change.
    let fitRaf = 0;
    window.addEventListener("resize", () => {
      if (fitRaf) cancelAnimationFrame(fitRaf);
      fitRaf = requestAnimationFrame(() => {
        fitRaf = 0;
        fitBoard();
      });
    });
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => fitBoard());
      const stage = document.querySelector(".board-column .board-stage");
      if (stage) ro.observe(stage);
    }
    $("btnRunReview").classList.add("review-cta");

    try {
      const [, { state, web_outfits }] = await Promise.all([
        refreshLlmStatusBadge(),
        apiGet("/api/state"),
      ]);
      try {
        const { createActor } = await import("./web_actor.js");
        App.webActor = createActor(toast, web_outfits);
      } catch {
        $("importWebModel").disabled = true;
        $("webStage").classList.remove("hidden");
        $("webActorStatus").textContent = "立绘加载失败，请刷新页面重试";
      }
      applyState(state, { autoFlip: true, resetClock: true, snapToEnd: true });
      if (state.review) switchSidebarTab("review");
      prewarmVoice();

      if (state.has_pending_commentary) {
        App.webActor?.react("wave", {board:true});
        triggerAsyncCommentary();
      }
    } catch (err) {
      toast("连接对弈服务失败：" + err.message, "error", 6000);
    }
  }

  window.addEventListener("DOMContentLoaded", init);
  window.__bandoriChess = {
    App,
    renderPosition,
    setViewPly,
    GAL,
    galPresentLine,
    galTypewrite,
    extractFocusSquares,
    linePerformance,
  };
})();
