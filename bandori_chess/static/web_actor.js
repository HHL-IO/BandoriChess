import { MochiView } from "/web-stage/runtime.js";
import { runStage } from "/web-stage/clock.js";

const sample = "/web-stage/lin/lin.model3.json";
const normalize = name => name.trim().toLowerCase().replace(/^(mtn|exp)_/, "")
  .replace(/(\.exp3|_[clr])$/, "").replace(/\d+$/, "").replace(/[^a-z0-9]/g, "");
const cues = {
  watch: ["看棋", -.2, .12, .1],
  thinking: ["思考", -.85, .33, .35, "think", "question", "serious", "look"],
  question: ["疑惑", -.5, .2, .28, "thinking", "surprised"],
  denial: ["摇头", .36, -.15, .6, "serious", "sad"],
  shy: ["害羞", .32, .6, -.45, "smile", "nod"],
  serious: ["专注", -.15, .4, 1, "focus", "check", "look"],
  surprised: ["惊讶", .26, -.9, -1, "surprise", "shock", "amazed", "question"],
  smile: ["微笑", .55, .06, -.22, "happy", "warm", "bsmile", "nod"],
  wink: ["眨眼", .8, .2, -.25, "warm", "smirk", "smile", "nod"],
  kime: ["自信", -.45, -.28, .7, "confident"],
  sad: ["失落", .4, .85, -.35, "sigh"],
  angry: ["生气", -.42, .3, 1, "anger"],
  nod: ["点头", .1, .1, .12, "yes", "smile"],
  wave: ["招手", .32, .05, -.2, "greeting", "warm", "bye", "smile", "nod"],
};
const aliases = {
  kandou: "surprised", odoodo: "surprised", shock: "surprised", surprise: "surprised",
  shame: "smile", laugh: "smile", happy: "smile", sing: "smile", niya: "wink",
  cry: "sad", sigh: "sad", pui: "angry", gattsu: "kime", jaan: "wave", bye: "wave",
  greeting: "wave", think: "thinking",
  ando: "smile", upset: "surprised", panic: "surprised",
};

// The player samples one mouth level every 40 ms. Prefer a quiet syllable
// boundary near the middle, but leave enough time to see both gestures.
function transitionTime(levels, duration, requirePause=false) {
  if (!(duration > 0) || !Number.isFinite(duration)) return 1.1;
  const midpoint = duration * .46;
  if (duration < 2.4) return midpoint;
  let best = midpoint, cost = Infinity;
  for (let i = Math.ceil(duration * .32 * 25); i < Math.min(levels.length - 2, duration * .65 * 25); i++) {
    const loudness = Math.max(levels[i], levels[i+1], levels[i+2]);
    const score = loudness + 40 * Math.abs(i / 25 - midpoint) / duration;
    if (loudness <= 22 && score < cost) {
      best = i / 25;
      cost = score;
    }
  }
  return requirePause && !Number.isFinite(cost) ? null : best;
}

const studying = tag => ["thinking", "serious", "question"].includes(aliases[tag] || tag);

// A glance is independent of the motion track. Seek directly to either side of it.
function lineLook(line, time, duration, at) {
  const study = studying(line.action);
  if (line.lead && time < at) return studying(line.lead) ? (line.leadLook || line.look) : null;
  if (duration < 4.8 || !Number.isFinite(duration)) return study ? line.look : null;
  if (line.lead && studying(line.lead) !== study) {
    return study && time < duration - .95 ? line.look : null;
  }
  if (at == null) return study && time < duration - .95 ? line.look : null;
  if (study) return time < at ? (line.leadLook || line.look) : (line.leadLook && line.leadLook !== line.look && time < duration - .95 ? line.look : null);
  return time >= at && time < at + Math.min(1.25, duration * .17) ? line.look : null;
}

// Models stay in this tab. Each opponent has a separate list and a committed choice.
export function createActor(toast, outfits = {}) {
  const $ = id => document.getElementById(id);
  const stage = $("webStage"), canvas = $("webActor"), status = $("webActorStatus");
  const picker = $("setupCostume"), imports = new Map(), choices = new Map();
  let view, model, target, loadId = 0, cue, label, lip, eyes, selected;
  let mood = null, faceTicket = 0;
  let resourceFiles = null;
  const variants = new Map();
  let heightRatio = 720 / 640;
  const logFailure = () => toast("此模型的部分动作无法播放", "warn");
  // Built once per loaded model; the original .find() stays as a fallback so
  // unusual runtimes keep working exactly as before.
  function indexResources(runtime) {
    const expressions = new Map();
    for (const e of runtime.settings?.expressions || []) {
      if (e.name && e.file) expressions.set(e.name, e.file);
    }
    const motions = new Map();
    for (const g of runtime.settings?.motions || []) {
      if (g.group && g.entries?.[0]?.file) motions.set(g.group, g.entries[0].file);
    }
    return {expressions, motions};
  }
  function menu(character) {
    selected = character;
    for (const id of imports.get(character)?.keys() || []) picker.add(new Option(`本地 · ${id.slice(6)}`, id));
    if (choices.has(character)) picker.value = choices.get(character);
  }
  $("importWebModel").onclick = () => $("webFolder").click();
  $("webFolder").onchange = e => {
    const files = Array.from(e.target.files);
    e.target.value = "";
    const settings = files.filter(f => f.name.endsWith(".model3.json"));
    if (settings.length !== 1 || !files.some(f => f.name.endsWith(".moc3"))) {
      toast("请选择包含一个 .model3.json 和对应 .moc3 的模型文件夹", "warn");
      return;
    }
    const name = settings[0].name.slice(0, -".model3.json".length) || "本地模型";
    if (!imports.has(selected)) imports.set(selected, new Map());
    const id = `local:${name}`;
    const entries = imports.get(selected);
    if (!entries.has(id)) picker.add(new Option(`本地 · ${name}`, id));
    entries.set(id, files);
    $("setupRandomCostume").checked = false;
    picker.disabled = false;
    picker.value = id;
    toast("已选中本地模型，开局后生效 · 仅当前页面使用", "success");
  };
  function fit() {
    // A tall stage leaves a transparent gap below a width-limited model.
    // Align just its canvas to the bottom without changing the board grid.
    canvas.style.height = `${Math.min(stage.clientHeight, stage.clientWidth * heightRatio)}px`;
    canvas.style.top = "auto";
  }
  new ResizeObserver(fit).observe(stage);

  // Resting faces should leave blinking, gaze and speech entirely to the live tracks.
  async function restFace() {
    const actor = model, ticket = ++faceTicket;
    delete stage.dataset.expression;
    if (!actor) return;
    const expression = mood?.rest && actor.expressions.find(n => normalize(n) === mood.rest);
    const runtime = actor.runtime;
    const file = expression && (resourceFiles?.expressions.get(expression) ??
      runtime.settings.expressions.find(e => e.name === expression)?.file);
    if (!file) {
      actor.clearExpression({fadeOut:.35});
      return;
    }
    const mask = await runtime.loadExpression(file).catch(() => null);
    if (model !== actor || ticket !== faceTicket) return;
    if (!mask) {
      actor.clearExpression({fadeOut:.35});
      return;
    }
    const weight = mood.strength * .23;
    const parameters = mask.parameters.filter(p => /brow|eyelid|mouthform|mouthstrength|emo\d/i.test(p.id))
      .map(p => ({...p, value: p.blend === "Multiply" ? 1 + (p.value-1)*weight : p.value*weight}));
    runtime.playExpression({...mask, parameters, fadeIn:.4, fadeOut:.3});
    stage.dataset.expression = expression;
  }
  function setMood(next) {
    const changed = mood?.rest !== next?.rest || mood?.strength !== next?.strength;
    mood = next;
    stage.dataset.mood = mood?.label || "";
    if (changed && (!cue || cue.action === "watch")) restFace().catch(logFailure);
  }
  function idle() {
    const wasActive = !!cue;
    cue = null;
    stage.dataset.action = "idle";
    stage.dataset.speaking = "false";
    stage.dataset.gaze = "center";
    stage.dataset.gazeZone = "center";
    stage.dataset.mouth = "0";
    gazeTarget = [0, 0];
    if (!model) return;
    status.textContent = label;
    model.stopLooking();
    // Let a short body gesture finish with its own fade. New gestures crossfade
    // through the runtime's priority queue instead of snapping to the bind pose.
    delete stage.dataset.motion;
    if (wasActive) restFace().catch(logFailure);
    if (lip) {
      model.setParameter(lip, 0);
      stage.dataset.mouth = "0";
    }
  }
  function choose(names, list, track) {
    for (const name of names) {
      const matches = list.filter(n => normalize(n) === name);
      if (!matches.length) continue;
      const key = `${track}:${name}`;
      const index = (variants.get(key) || 0) % matches.length;
      variants.set(key, index + 1);
      return matches[index];
    }
  }
  function gesture({action, tag, line}) {
    // A pause or seek revisits the same line. Rotate variants only for a new take.
    const cached = line?.gestures?.get(tag);
    if (cached?.actor === model) return cached;
    const [, , , , ...other] = cues[action];
    const names = [tag, action, ...other].map(normalize).filter(Boolean);
    const expression = choose(names, model.expressions, "face");
    const groups = model.motionGroups.filter(g => g.count && g.name !== "Idle").map(g => g.name);
    const motion = choose(names, groups.filter(n => n.endsWith("_C")), "motion") ||
      choose(names, groups, "motion");
    const result = {actor:model, expression, motion};
    if (line) (line.gestures ??= new Map()).set(tag, result);
    return result;
  }
  function directGaze(look) {
    stage.dataset.gaze = look ? "board" : "center";
    stage.dataset.gazeZone = look?.[2] || (look ? "board" : "center");
    gazeTarget = look ? [look[0], look[1]] : [0, 0];
    if (look) model.lookAt(look[0], look[1]);
    else model.stopLooking();
  }
  async function perform() {
    if (!model) return;
    if (!cue) return restFace();
    const active = cue, actor = model;
    const { action, look } = active;
    ++faceTicket;
    delete stage.dataset.motion;
    delete stage.dataset.expression;
    directGaze(look);
    status.textContent = `${label} · ${cues[action][0]}`;
    if (action === "watch") return restFace();
    const {expression, motion} = gesture(active);
    // Load before starting: an older, slower ZIP read must not take over a new cue.
    const runtime = actor.runtime;
    const file = resourceFiles?.motions.get(motion) ??
      runtime.settings.motions.find(g => g.group === motion)?.entries[0]?.file;
    const face = resourceFiles?.expressions.get(expression) ??
      runtime.settings.expressions.find(e => e.name === expression)?.file;
    const [body, mask] = await Promise.allSettled([
      file && runtime.loadMotion(file), face && runtime.loadExpression(face),
    ]);
    if (model !== actor || cue !== active) return;
    if (body.value) {
      const started = runtime.playMotion(body.value, {priority:3, sound:false, fadeIn:.19, fadeOut:.28});
      if (started) stage.dataset.motion = motion;
    }
    if (mask.value) {
      runtime.playExpression({...mask.value, fadeIn:.16, fadeOut:.22});
      stage.dataset.expression = expression;
    } else {
      actor.clearExpression({fadeOut:.2});
    }
    if (body.status === "rejected" || mask.status === "rejected") logFailure();
  }
  function react(tag, {look=null, delay=2350, board=false, line=null, audio=null, levels=[], next="", at=0} = {}) {
    if (board && cue && !cue.board) return;
    const action = Object.hasOwn(aliases,tag) ? aliases[tag] : (Object.hasOwn(cues, tag) ? tag : "nod");
    const now = performance.now();
    cue = {action, tag, audio, levels, look, board, line, start:now, end:now+delay, next, at};
    stage.dataset.action = action;
    stage.dataset.speaking = String(!!audio);
    perform().catch(logFailure);
  }
  function present(line, audio=null, levels=[], waiting=false) {
    const {lead, action} = line;
    const duration = audio ? audio.duration : line.duration;
    const at = audio ? transitionTime(levels, duration, !lead) : duration * .42;
    const first = lead && (!audio || audio.currentTime < at);
    const tag = first ? lead : action;
    const next = first && !waiting ? action : "";
    // When TTS arrives, attach the clock without restarting the opening gesture.
    if (audio && cue?.line === line && cue.tag === tag) {
      Object.assign(cue, {audio, levels, at, next, waiting:false});
      stage.dataset.speaking = "true";
      return;
    }
    const look = lineLook(line, audio?.currentTime ?? 0, duration, at);
    react(tag, {line, audio, levels, next, at, look, delay:waiting ? 4500 : duration*1000});
    cue.waiting = waiting;
  }
  let tilt=0, nod=0, brow=0, gazeX=0, gazeY=0, gazeTarget=[0, 0];
  function frame(now, dt) {
    if (!model) return;
    if (cue && (cue.audio ? cue.audio.paused || cue.audio.ended : now > cue.end)) idle();
    if (cue?.line && !cue.waiting) {
      const {next, audio, levels, line, end, at} = cue;
      const time = audio ? audio.currentTime : line.duration - (end-now)/1000;
      const look = lineLook(line, time, audio?.duration ?? line.duration, at);
      if (next && time >= at) {
        react(next, {line, audio, levels, look, at, delay:end-now});
      } else if (look !== cue.look) {
        cue.look = look;
        directGaze(look);
      }
    }
    const t = cue ? (now-cue.start)/1000 : 0;
    const [ , lean, pitch, focus] = cue ? cues[cue.action] : ["",0,0,0];
    const amount = Math.min(1, dt*10);
    const gazeAmount = Math.min(1, dt*7);
    tilt += (lean-tilt)*amount;
    const dip = cue?.action === "nod" && t < .85 ? .85*Math.sin(t*7.4) : 0;
    nod += (pitch+dip-nod)*amount;
    brow += (focus-brow)*amount;
    gazeX += (gazeTarget[0]-gazeX)*gazeAmount;
    gazeY += (gazeTarget[1]-gazeY)*gazeAmount;
    if (target === sample) {
      model.setParameter("ParamChessTilt", Math.max(-1, Math.min(1, tilt + gazeX * .28)));
      model.setParameter("ParamChessNod", Math.max(-1, Math.min(1, nod - gazeY * .22)));
      model.setParameter("ParamChessFocus", brow);
    }
    if (eyes) model.setParameter(eyes, cue?.action === "wink" && t>.18 && t<.55 ? 0 : 1);
    if (lip) {
      // The media clock handles pauses, seeks and background tabs without a second player.
      const pos = cue?.audio ? cue.audio.currentTime * 25 : 0;
      const i = Math.floor(pos), a = cue?.levels[i] || 0, b = cue?.levels[i+1] || 0;
      const value = (a + (b-a)*(pos-i))/100;
      model.setParameter(lip, value);
      const meter = String(Math.round(value*100));
      if (stage.dataset.mouth !== meter) stage.dataset.mouth = meter;
    }
  }
  async function select(character, costume) {
    const choice = choices.get(character) || costume;
    const item = outfits[character]?.find(entry => entry.id === choice);
    const input = item ? `/web-models/${item.id}/actor.model3.json` : imports.get(character)?.get(choice) || sample;
    if (target === input && stage.dataset.state !== "error") return;
    target = input;
    const ticket = ++loadId;
    idle();
    stage.classList.remove("hidden");
    stage.dataset.state = "loading";
    status.textContent = "正在准备立绘…";
    model = null;
    resourceFiles = null;
    try {
      if (!view) {
        view = new MochiView(canvas, {autoStart:false, look:"off", fit:1});
        runStage(view,frame);
      }
      const next = await view.load(input);
      if (ticket !== loadId) return;
      model = next;
      resourceFiles = indexResources(model.runtime);
      variants.clear();
      canvas.style.transformOrigin = "50% 12%";
      canvas.style.transform = item ? "scale(1.85)" : "";
      const box = model.canvas;
      heightRatio = (box.top-box.bottom)/(box.right-box.left);
      fit();
      label = item?.name || choice?.slice(6) || "小凛 · 示例立绘";
      stage.dataset.model = choice || "sample";
      status.textContent = label;
      lip = model.parameters.find(p => /mouthopen/i.test(p.id))?.id;
      eyes = !item && model.parameters.find(p => p.id === "ParamEyeLOpen")?.id;
      // The expression and motion tracks run after base parameter writes.
      // Apply the audio clock at the lip-sync step so they cannot close the mouth.
      const sync = model.runtime.animator.lipSync;
      if (sync && item) sync.setLive({next:()=>Number(stage.dataset.mouth||0)/100}, "replace");
      tilt=nod=brow=gazeX=gazeY=0;
      stage.dataset.state = "ready";
      stage.dataset.mouth = "0";
      perform().catch(logFailure);
    } catch {
      if (ticket !== loadId) return;
      stage.dataset.state = "error";
      if (input !== sample) {
        choices.delete(character);
        toast("本地模型载入失败，已恢复示例立绘", "warn");
        return select(character, "");
      }
      status.textContent = "网页立绘不可用，请检查 WebGL2 支持";
    }
  }
  return {
    select, menu, react, idle, present, setMood,
    cancelLine() { if (cue?.line) idle(); },
    localId: character => choices.get(character),
    localName: character => choices.get(character)?.slice(6),
    commit(character, choice) {
      choices.clear();
      if (imports.get(character)?.has(choice)) choices.set(character, choice);
    },
  };
}
